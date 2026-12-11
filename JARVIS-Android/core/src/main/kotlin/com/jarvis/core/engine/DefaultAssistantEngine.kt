package com.jarvis.core.engine

import com.jarvis.core.agent.AgentLoop
import com.jarvis.core.agent.Compose
import com.jarvis.core.agent.Executed
import com.jarvis.core.agent.Honesty
import com.jarvis.core.agent.Prompts
import com.jarvis.core.agent.ToolExecutor
import com.jarvis.core.agent.WorldContext
import com.jarvis.core.ai.LlmErrorKind
import com.jarvis.core.ai.LlmEvent
import com.jarvis.core.ai.LlmException
import com.jarvis.core.ai.LlmGateway
import com.jarvis.core.ai.LlmRole
import com.jarvis.core.brain.Brain
import com.jarvis.core.greeting.Greeting
import com.jarvis.core.link.Handoff
import com.jarvis.core.link.PcLink
import com.jarvis.core.lock.LockPolicy
import com.jarvis.core.lock.LockState
import com.jarvis.core.model.ActionType
import com.jarvis.core.model.AssistantReply
import com.jarvis.core.model.Card
import com.jarvis.core.model.CardItem
import com.jarvis.core.model.Origin
import com.jarvis.core.model.Outcome
import com.jarvis.core.model.ReplyKind
import com.jarvis.core.model.Requirement
import com.jarvis.core.model.UiAction
import com.jarvis.core.offline.OfflineParser
import com.jarvis.core.ports.ImageEvent
import com.jarvis.core.ports.ImageEventType
import com.jarvis.core.ports.PermState
import com.jarvis.core.ports.ReminderState
import com.jarvis.core.ports.Services
import com.jarvis.core.ports.SpeechChannel
import com.jarvis.core.routing.CapabilityRouter
import com.jarvis.core.safety.Safety
import com.jarvis.core.settings.Keys
import com.jarvis.core.tools.ToolContext
import com.jarvis.core.tools.impl.T
import com.jarvis.core.tools.impl.ToolRegistry
import com.jarvis.core.util.stripWake
import com.jarvis.core.wake.WakeText
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Deferred
import kotlinx.coroutines.async
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.delay
import kotlinx.coroutines.channels.BufferOverflow
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlin.random.Random

/**
 * The assistant engine (port of Engine.py): one place where text / voice requests become actions.
 *
 *     safety guard → pending question → AI agent (tools) → [no AI reachable: offline command parser] → honest result → delivery (speech policy, lock redaction) → memory
 *
 * Requests never interleave (one [Mutex]), a duplicate within 1.5 s is ignored, [cancel] stops the request in flight and the speech.
 * Everything the UI needs is on [state] and [events]; nothing here touches Android.
 */
class DefaultAssistantEngine(
    private val services: Services,
    private val llm: LlmGateway,
    private val scope: CoroutineScope,
    private val registry: ToolRegistry = ToolRegistry.default(services),
    private val lockPolicy: LockPolicy = LockPolicy(services.settings, services.clock),
    private val router: CapabilityRouter = CapabilityRouter(services, registry),
    /** Live keyguard state for things the engine does on its own (reminder delivery, greeting, image results). */
    private val lockProvider: () -> LockState = { LockState.UNLOCKED },
    private val onlineProvider: () -> Boolean = { services.permissions.state(Requirement.NETWORK) != PermState.DENIED },
    private val rng: Random = Random.Default,
    /** Long-term memory (docs/BRAIN.md); null = off. */
    private val brain: Brain? = null,
    /** The paired PC (docs/LINK_PROTOCOL.md); a provider because the link is built after the engine. */
    private val pcProvider: () -> PcLink? = { null },
) : AssistantEngine {

    val dialog = Dialog(services.clock)
    val executor = ToolExecutor(registry, services, lockPolicy)
    private val agent = AgentLoop(llm, executor, services)
    private val world = WorldContext(services, registry, router, lockPolicy)
    internal val parser = OfflineParser(services, registry.organizer) { name, args, ctx -> executor.execute(name, args, ctx) }

    private val _state = MutableStateFlow(EngineState.IDLE)
    override val state: StateFlow<EngineState> = _state
    private val _events = MutableSharedFlow<EngineEvent>(replay = 0, extraBufferCapacity = 128, onBufferOverflow = BufferOverflow.DROP_OLDEST)
    override val events: SharedFlow<EngineEvent> = _events

    private val gate = Mutex()
    private val speechGate = Mutex()
    private var current: Deferred<AssistantReply>? = null
    private var lastSubmit: Pair<String, Long> = "" to 0L
    private var lastReply: AssistantReply? = null
    private val noteTimes = HashMap<String, Long>()

    init {
        scope.launch {
            llm.events.collect { ev ->
                if (ev is LlmEvent.Fallback) notice("fb:${ev.to}", NoticeLevel.INFO, "Using backup AI", "${ev.failed.joinToString()} didn't work (${ev.why.take(90)}). Answered by ${ev.to}.", 120_000)
            }
        }
        scope.launch { services.images.events.collect { onImageEvent(it) } }
    }

    // ================================================================================================ public API
    override fun aiReady(): Boolean = llm.configured()

    override fun setListening(listening: Boolean) {
        if (listening && (_state.value == EngineState.IDLE || _state.value == EngineState.ERROR)) _state.value = EngineState.LISTENING
        else if (!listening && _state.value == EngineState.LISTENING) _state.value = EngineState.IDLE
    }

    override fun cancel() {
        services.speaker.stop()
        val j = synchronized(this) { current }
        j?.cancel()
        if (_state.value != EngineState.IDLE) _state.value = EngineState.IDLE
    }

    override suspend fun submit(text: String, origin: Origin, lock: LockState, echo: Boolean): AssistantReply {
        val t = text.trim()
        if (t.isEmpty()) return AssistantReply.chat("I didn't catch that. Could you say it again?", "mic-off").copy(speak = false)
        val now = services.clock.nowMs()
        val (prevText, prevAt) = lastSubmit
        if (t.lowercase() == prevText && now - prevAt < DUPLICATE_MS) {
            services.log.i("Engine", "ignored a duplicate submit")
            return (lastReply ?: AssistantReply.chat("One moment.")).copy(speak = false, extras = (lastReply?.extras ?: emptyMap()) + ("duplicate" to true))
        }
        lastSubmit = t.lowercase() to now

        // only the name was said: wake up, start listening
        val wake = WakeText.extractCommand(t, services.settings.wakeWords())
        if (wake.matched && wake.rest.isEmpty()) {
            if (echo) _events.emit(EngineEvent.UserSaid(t, origin))
            val ack = listOf("Yes, {a}?", "I'm listening, {a}.", "Go ahead, {a}.", "At your service, {a}.")[rng.nextInt(4)].replace("{a}", Greeting.address(services.settings.userName()))
            val reply = AssistantReply(ack, kind = ReplyKind.CHAT, icon = "mic", speak = false, extras = mapOf("quiet" to true, "listen" to true, "expect_reply" to true))
            services.memory.rememberTurn(t, ack)
            _events.emit(EngineEvent.AssistantSaid(reply, origin))
            return reply
        }
        if (echo) _events.emit(EngineEvent.UserSaid(t, origin))

        val job = scope.async { gate.withLock { handle(t, origin, lock) } }
        synchronized(this) { current = job }
        try {
            return job.await()
        } catch (e: CancellationException) {
            if (!currentCoroutineContext().isActive) { job.cancel(); _state.value = EngineState.IDLE; throw e }
            _state.value = EngineState.IDLE
            return AssistantReply("Okay, I stopped.", kind = ReplyKind.CHAT, icon = "x", speak = false)
        } finally {
            synchronized(this) { if (current === job) current = null }
        }
    }

    override suspend fun greet(speak: Boolean) {
        val nowZ = services.clock.now()
        val now = nowZ.toLocalDateTime()
        val today = registry.reminders.upcoming().filter { it.due.toLocalDate() == now.toLocalDate() }
        val text = Greeting.startupMessage(today, now, services.settings.userName(), rng)
        services.memory.remember("assistant", text)
        val reply = AssistantReply(text, kind = ReplyKind.CHAT, icon = Greeting.icon(now), speak = false, extras = mapOf("greeting" to true), sensitive = today.isNotEmpty())
        val lock = lockProvider()
        val shown = lockPolicy.redact(reply, lock)
        _events.emit(EngineEvent.AssistantSaid(shown, Origin.SCHEDULED))
        _events.emit(EngineEvent.Activity(reply.icon, shown.text.take(90), true))
        if (speak && !muted() && services.settings.flag(Keys.SPEAK_GREETING, true)) scope.launch { speak(shown.text, SpeechChannel.GREETING) }
    }

    /**
     * Called by the alarm receiver when a reminder is due ([isTimer] = false: [id] is the reminder id) or by the timer service ([isTimer] = true: [id] is the
     * timer's label). Marks the reminder fired, tells every surface, and speaks it when the user wants that (lock-screen aware).
     */
    suspend fun deliverReminder(id: String, isTimer: Boolean = false) {
        val lock = lockProvider()
        if (isTimer) {
            val label = id.ifBlank { "Timer" }
            _events.emit(EngineEvent.ReminderFired(id, label, true))
            _events.emit(EngineEvent.Activity("clock", "$label finished", true))
            if (services.settings.flag(Keys.SPEAK_REMINDERS, true) && !muted()) speak("Your ${label.lowercase()} is finished.", SpeechChannel.REMINDER)
            return
        }
        // The alarm receiver may already have marked it FIRED (to post its notification); a reminder that is still PENDING here fired early, was cancelled or is
        // a duplicate, and stays silent.
        val r = registry.reminders.onFired(id)
            ?: services.reminders.get(id)?.takeIf { it.state == ReminderState.FIRED && it.firedAt?.let { f -> services.clock.instant().epochSecond - f.epochSecond in 0..120 } == true }
            ?: run { services.log.i("Engine", "a reminder alarm was ignored (missing, early, cancelled or already delivered)"); return }
        val secret = lockPolicy.effectivelyLocked(lock)
        _events.emit(EngineEvent.ReminderFired(r.id, if (secret) "You have a reminder." else r.text, false))
        _events.emit(EngineEvent.Activity("bell", if (secret) "Reminder" else "Reminder: ${r.text}", true))
        if (services.settings.flag(Keys.SPEAK_REMINDERS, true) && !muted()) speak(if (secret) "You have a reminder. Unlock your phone to see it." else "Reminder: ${r.text}.", SpeechChannel.REMINDER)
    }

    /** Reports something that finished AFTER the reply (a finished image, a quick reply): shown, stored, and spoken when asked. */
    suspend fun announce(reply: AssistantReply) {
        val lock = lockProvider()
        val shown = lockPolicy.redact(reply, lock)
        services.memory.remember("assistant", reply.text)
        _events.emit(EngineEvent.AssistantSaid(shown, Origin.SCHEDULED))
        _events.emit(EngineEvent.Activity(shown.icon, shown.text.take(90), shown.ok))
        if (shown.speak && !muted() && shown.kind != ReplyKind.INFO && services.settings.flag(Keys.SPEAK_REPLIES, false)) speak(shown.text, SpeechChannel.REPLY)
    }

    // ================================================================================================ pipeline
    private suspend fun handle(text: String, origin: Origin, lock: LockState): AssistantReply {
        _state.value = EngineState.THINKING
        _events.emit(EngineEvent.Thinking("Thinking…"))
        val t0 = services.clock.nowMs()
        val ctx = ToolContext(services, origin, lock, dialog) { announce(it) }
        val raw = try {
            process(text, ctx)
        } catch (e: CancellationException) {
            throw e
        } catch (e: LlmException) {
            llmFailure(e)
        } catch (e: Exception) {
            services.log.e("Engine", "request failed: ${e.javaClass.simpleName}", e)
            notice("cmd", NoticeLevel.ERROR, "Command failed", e.javaClass.simpleName, 10_000)
            AssistantReply.error("Something went wrong while doing that. Nothing was changed that I know of; the details are in the app log.")
        }
        val reply = if (raw.kind != ReplyKind.ERROR && raw.text.trimEnd().endsWith("?") && raw.extras["expect_reply"] != true) raw.copy(extras = raw.extras + ("expect_reply" to true)) else raw
        services.log.i("Engine", "handled a request in ${services.clock.nowMs() - t0} ms -> kind=${reply.kind} ok=${reply.ok}")
        if (reply.kind != ReplyKind.ERROR && reply.extras["duplicate"] != true) {
            services.memory.rememberTurn(text, reply.text)
            if (reply.kind == ReplyKind.CHAT && !reply.sensitive && reply.extras["expect_reply"] != true) com.jarvis.core.tools.impl.FollowupMemory.f.rememberReply(reply.text)
            if (reply.kind == ReplyKind.ACTION && reply.ok) dialog.noteAction(reply.text.take(140).trimEnd('.'))
            afterTurn(text, reply, lock, origin)
        }
        lastReply = reply
        return deliver(reply, origin, lock)
    }

    private suspend fun process(text: String, ctx: ToolContext, depth: Int = 0): AssistantReply {
        if (Safety.isDeleteRequest(text)) return AssistantReply(Safety.refusal(text), ok = false, kind = ReplyKind.BLOCKED, icon = "shield")
        var clean = stripWake(text, services.settings.wakeWords()).ifEmpty { text }
        if (dialog.waiting() != null) dialog.resume(clean)?.let { return it }
        if (depth == 0) {
            when (val fu = followups(clean, ctx)) {
                is AssistantReply -> return fu
                is String -> clean = fu
            }
        }
        val (pre, rewritten) = memoryAndLink(clean, ctx, depth)
        if (pre != null) return pre
        clean = rewritten
        val agentOn = services.settings.flag(Keys.AGENT_MODE, true)
        if (!agentOn) return route(clean, ctx)
        if (!llm.configured()) {
            // no AI at all: simple commands still work
            runOffline(clean, ctx)?.let { return it }
            return AssistantReply.error(
                "I can't answer open questions yet because no AI is set up. Simple commands like timers, volume, calls and opening apps still work — or add an AI key in Settings.",
                "key", listOf(Requirement.API_KEY), listOf(T.grantAction(Requirement.API_KEY)),
            )
        }
        // v1.4.1: unmistakable single commands ("call Mom", "open WhatsApp", "flashlight on", "timer 5 minutes") run straight away through
        // the same tool executor - no AI round trip first. That round trip was most of the delay for calls and opening apps.
        if (services.settings.flag(Keys.FAST_COMMANDS, true)) fastPath(clean, ctx)?.let { return it }
        return try {
            val online = onlineProvider()
            val prompt = Prompts.agent(services.settings.assistantName(), services.settings.userName(), services.clock.now(), worldBlock(ctx.lock, online, clean))
            agent.run(clean, ctx, prompt, router.toolsFor(ctx.lock, online)) { label -> _events.tryEmit(EngineEvent.Thinking(label)) }
        } catch (e: LlmException) {
            if (!services.settings.flag(Keys.AGENT_FALLBACK, true)) throw e
            services.log.i("Engine", "agent unavailable (${e.kind}) — trying the offline command parser")
            val offline = runOffline(clean, ctx)
            when {
                offline != null -> offline.copy(extras = offline.extras + ("offline" to true))
                e.kind == LlmErrorKind.MODEL -> route(clean, ctx)    // the AI works but can't call tools: plain chat
                else -> throw e
            }
        }
    }

    // ================================================================================================ follow-ups (docs/tests/followup_cases.json)
    /**
     * "call him" / "send it to her" / "play the 4th one" are resolved from what was said before; "find the best songs of X and play the 4th" runs as two
     * steps; WhatsApp calls, nearby places, location and Walls with Ear requests go straight to their tool (no AI needed). Returns the text to go on with,
     * or a finished reply.
     */
    private suspend fun followups(clean: String, ctx: ToolContext): Any {
        val fu = com.jarvis.core.tools.impl.FollowupMemory.f
        val resolved = fu.resolve(clean)
        if (resolved != clean) { services.log.i("Engine", "follow-up resolved"); _events.tryEmit(EngineEvent.Thinking(resolved.take(80))) }
        fu.split(resolved)?.let { steps ->
            _events.tryEmit(EngineEvent.Thinking("Finding ${steps[0].second}…"))
            val ex = executor.execute("find_songs", mapOf("query" to steps[0].second, "pick" to steps[1].second.toInt()), ctx)
            return ex.outcome.reply ?: AssistantReply(ex.outcome.note, ok = ex.outcome.ok, icon = "music")
        }
        val wa = fu.needsConfirmation(resolved)
        if (wa.isNotEmpty()) {
            val who = Regex("(?i)\\b(?:please|jarvis|make|place|start|do|a|an|the|whats ?app|wa|video|voice|audio|call|calling|on|with|to|my|phone|now)\\b").replace(resolved, " ")
                .replace(Regex("\\s+"), " ").trim(' ', ',', '.', '!', '?')
            if (who.isNotEmpty()) {
                fu.rememberPerson(who)
                val ex = executor.execute("call", mapOf("contact" to who, "service" to "whatsapp", "video" to resolved.lowercase().contains("video")), ctx)
                return ex.outcome.reply ?: AssistantReply(ex.outcome.note, ok = ex.outcome.ok, icon = "phone")
            }
        }
        SPLIT.matchEntire(resolved)?.let { m ->                    // "open YouTube in split screen" / "... in a floating window"
            val ex = executor.execute("open_split", mapOf("app" to m.groupValues[1].trim(), "mode" to if (m.groupValues[2].lowercase().contains("split")) "split" else "floating"), ctx)
            return ex.outcome.reply ?: AssistantReply(ex.outcome.note, ok = ex.outcome.ok, icon = "columns")
        }
        fu.direct(resolved)?.let { (tool, args0) ->
            var args: Map<String, Any?> = args0
            if (tool == "ear" && args0["action"] == "listen" && Regex("(?i)\\b(?:phone|mobile)(?:'?s)?\\b").containsMatchIn(resolved) &&
                !Regex("(?i)\\b(?:pc|computer|laptop|desktop)(?:'?s)?\\s+(?:mic|microphone)\\b|listen (?:to|through) (?:my |the )?(?:pc|computer|laptop|desktop)").containsMatchIn(resolved))
                args = mapOf("action" to "stream")                        // "turn on my phone's mic and play it on the PC": the PC listens to this phone
            if (tool == "location" && args0["action"] == "where_is_phone") args = mapOf("action" to "where_am_i")
            _events.tryEmit(EngineEvent.Thinking(when (tool) { "places" -> "Searching nearby…"; "ear" -> "Connecting the microphone…"; else -> "Checking the location…" }))
            val ex = executor.execute(tool, args, ctx)
            return ex.outcome.reply ?: AssistantReply(ex.outcome.note, ok = ex.outcome.ok, icon = "map-pin")
        }
        fu.noteRequest(resolved)
        return resolved
    }

    private val SPLIT = Regex("(?i)^(?:please\\s+)?(?:open|launch|start|show)\\s+(.+?)\\s+(?:in|as|on)\\s+(?:a\\s+|the\\s+)?(split(?:\\s*screen|\\s+view|\\s+window)?|floating(?:\\s+window)?|pop[\\s-]?up(?:\\s+window)?|small window|mini window)\\s*[.!?]*$")

    // ================================================================================================ memory + PC link
    private fun brainOn(): Brain? = brain?.takeIf { services.settings.flag(Keys.BRAIN_ENABLED, true) }

    /**
     * (reply or null, text to work on). Memory statements and questions are answered from the vault (no AI needed), a learned command runs its
     * steps, "my brother" becomes the name the vault knows, and requests that only the PC can do (or said "on my PC") are handed to it.
     */
    private suspend fun memoryAndLink(clean0: String, ctx: ToolContext, depth: Int): Pair<AssistantReply?, String> {
        var clean = clean0
        val b = brainOn()
        val locked = lockPolicy.effectivelyLocked(ctx.lock)
        if (b != null) {
            b.capture(clean)?.let { cap ->
                if (locked && cap.kind != "refused") return AssistantReply("Unlock your phone first: what I remember about you is private.", ok = false, kind = ReplyKind.CHAT, icon = "lock") to clean
                cap.actions["set_username"]?.let { services.settings.set(Keys.USERNAME, it) }
                val icon = when (cap.kind) { "refused" -> "shield"; "answer" -> "database"; "command" -> "zap"; else -> "database" }
                return AssistantReply(cap.reply, ok = cap.kind != "refused", kind = if (cap.kind == "answer") ReplyKind.CHAT else ReplyKind.ACTION, icon = icon, sensitive = true) to clean
            }
            if (depth == 0) b.commandFor(clean)?.let { (note, steps) ->
                val parts = ArrayList<String>()
                var ok = true
                for (step in steps) {
                    _events.tryEmit(EngineEvent.Thinking("${note.title}: $step"))
                    val r = process(step, ctx, depth + 1)
                    ok = ok && r.ok
                    r.text.trim().takeIf { it.isNotEmpty() }?.let { parts += if (it.last() in ".!?") it else "$it." }
                }
                return AssistantReply("${note.title}: " + parts.joinToString(" "), ok = ok, kind = ReplyKind.ACTION, icon = "zap") to clean
            }
            if (!locked) clean = b.expand(clean)
        }
        val link = pcProvider()
        if (link != null && ctx.origin != Origin.REMOTE && link.paired()) Handoff.bandoorAction(clean)?.let { act ->
            if (act == "unlock" && locked) return AssistantReply("Unlock this phone first, then I can open your PC.", ok = false, kind = ReplyKind.BLOCKED, icon = "lock") to clean
            _events.tryEmit(EngineEvent.Thinking(if (act == "lock") "Sealing ${link.pcName()}…" else "Talking to ${link.pcName()}…"))
            val res = link.bandoor(act)
            val t = res.text.trim().ifEmpty { if (res.ok) "Done." else "Your PC couldn't do that." }
            return AssistantReply(t, ok = res.ok, kind = if (res.ok) ReplyKind.ACTION else ReplyKind.ERROR, icon = if (act == "unlock") "unlock" else "lock") to clean
        }
        if (link != null && ctx.origin != Origin.REMOTE && link.paired() && services.settings.flag(Keys.LINK_HANDOFF, true)) {
            val r = Handoff.route(clean, "android")
            if (r.target == "pc") {
                _events.tryEmit(EngineEvent.Thinking("Handing over to ${link.pcName()}…"))
                val res = link.runOnPc(r.text, ctx.origin.name.lowercase(), 30_000)
                val t0 = res.text.trim().ifEmpty { if (res.ok) "Done on your PC." else "Your PC couldn't do that." }
                val t = if (res.ok && !t0.lowercase().startsWith("on your pc")) "On your PC: $t0" else t0
                return AssistantReply(t, ok = res.ok, kind = if (res.ok) ReplyKind.ACTION else ReplyKind.ERROR, icon = if (res.ok) "monitor" else "alert") to clean
            }
            if (r.target == "local" && r.reason == "explicit") clean = r.text
        }
        return null to clean
    }

    /** The world block plus what memory knows about this request (only when personal data may be shared) and whether the PC is linked. */
    private suspend fun worldBlock(lock: LockState, online: Boolean, text: String): String {
        var w = world.block(dialog, lock, online)
        val b = brainOn()
        if (b != null && services.settings.flag(Keys.AI_SHARE_PERSONAL, true) && !lockPolicy.effectivelyLocked(lock)) {
            val mem = b.recall(text, services.settings.int(Keys.BRAIN_PROMPT_CHARS, 900).coerceIn(300, 4000))
            if (mem.isNotEmpty()) w += "\n\n" + mem
        }
        val link = pcProvider()
        if (link != null && link.connected()) w += "\n(The user's PC \"${link.pcName()}\" is connected through JARVIS Link: window control, typing and anything said 'on my PC' are handed to it automatically.)"
        return w
    }

    /** One line in today's Daily note; optionally the AI picks durable facts out of a conversation. */
    private fun afterTurn(text: String, reply: AssistantReply, lock: LockState, origin: Origin) {
        val b = brainOn() ?: return
        val private = lockPolicy.effectivelyLocked(lock) || reply.extras["secret"] == true
        scope.launch {
            try {
                if (services.settings.flag(Keys.BRAIN_DAILY_LOG, true)) b.log(if (origin == Origin.REMOTE) "(from PC) $text" else text, reply.text, "android", private)
                if (!private && reply.kind == ReplyKind.CHAT && services.settings.flag(Keys.BRAIN_AUTO_LEARN, false) && llm.configured())
                    b.learn(text, reply.text) { msgs -> llm.chat(msgs, LlmRole.CHAT, 0.2, 300) }
            } catch (e: CancellationException) { throw e } catch (e: Exception) { services.log.w("Engine", "memory work after a turn failed (${e.javaClass.simpleName})") }
        }
    }

    /** AgentMode Off (or the model cannot call tools): local commands first, then plain chat. */
    private suspend fun route(clean: String, ctx: ToolContext): AssistantReply {
        runOffline(clean, ctx)?.let { return it }
        if (!llm.configured()) throw LlmException("No AI provider is set up. Add a key in Settings to chat.", LlmErrorKind.NO_KEY)
        return chat(clean, ctx)
    }

    /** Chat only: the model talks, never acts. If its answer CLAIMS an action it could not have done, re-read the request as a command or say so plainly. */
    private suspend fun chat(clean: String, ctx: ToolContext): AssistantReply {
        val online = onlineProvider()
        val sys = Prompts.chat(services.settings.assistantName(), services.settings.userName(), services.clock.now(), worldBlock(ctx.lock, online, clean))
        val msgs = ArrayList<Map<String, Any?>>()
        msgs += mapOf("role" to "system", "content" to sys)
        services.memory.recent(AgentLoop.CONTEXT_TURNS).forEach { msgs += mapOf("role" to it.role, "content" to it.content) }
        msgs += mapOf("role" to "user", "content" to clean)
        val ans = Honesty.clean(llm.chat(msgs, LlmRole.CHAT, 0.7, 900))
        if (Honesty.claimsAction(ans)) {
            services.log.i("Engine", "chat answer claimed an action it can't have done")
            runOffline(clean, ctx)?.let { return it }
            return AssistantReply(Honesty.HONEST_FALLBACK, ok = false, kind = ReplyKind.CHAT, icon = "help-circle")
        }
        return AssistantReply(ans.ifEmpty { "I didn't catch that — could you say it again?" }, kind = ReplyKind.CHAT, icon = "message")
    }

    private val fastTools = setOf("call", "call_history", "open", "alarm", "timer", "system", "media", "navigate", "read_notifications", "calculate")
    private val fastWords = Regex("(?i)\\b(?:and then|then|after that|and also|if|unless|why|how|what|explain|tell me about|should|best|recommend)\\b")

    /** A single, clear command that the offline parser understands fully, using one of the quick tools: done without the AI. Else null. */
    private suspend fun fastPath(clean: String, ctx: ToolContext): AssistantReply? {
        if (clean.length > 70 || fastWords.containsMatchIn(clean) || clean.contains(" and ", ignoreCase = true)) return null
        val plan = try { parser.plan(clean, ctx) } catch (e: Exception) { null } ?: return null
        val only = plan.steps.singleOrNull() as? OfflineParser.Step.Invoke ?: return null
        if (plan.rest.isNotEmpty() || only.tool !in fastTools) return null
        val t0 = services.clock.nowMs()
        val ex = executor.execute(only.tool, only.args, ctx)
        services.log.i("Engine", "fast command ${only.tool} in ${services.clock.nowMs() - t0} ms (no AI round trip)")
        val reply = Compose.reply(ex.outcome.reply?.text.orEmpty(), listOf(ex), calledAny = ex.spec != null)
        return reply.copy(extras = reply.extras + ("fast" to true))
    }

    /** The offline command parser: its steps run through the very same [ToolExecutor] as the agent's tool calls. Null = not understood. */
    private suspend fun runOffline(clean: String, ctx: ToolContext): AssistantReply? {
        val plan = parser.plan(clean, ctx) ?: return null
        val steps = ArrayList<Executed>()
        for (s in plan.steps) {
            steps += when (s) {
                is OfflineParser.Step.Say -> Executed("say", emptyMap(), null, Outcome(s.reply.ok, s.reply.text, s.reply, verified = true))
                is OfflineParser.Step.Invoke -> executor.execute(s.tool, s.args, ctx)
                is OfflineParser.Step.Organize -> executor.organize(s.text, ctx)
            }
        }
        var text = steps.mapNotNull { it.outcome.reply?.text?.takeIf { t -> t.isNotBlank() } }.joinToString(" ")
        if (plan.rest.isNotEmpty()) text += (if (text.isEmpty()) "" else " ") + "I couldn't work out “${plan.rest.joinToString(" and ").take(80)}” without the AI, so I didn't do that part."
        val reply = Compose.reply(text, steps, calledAny = steps.any { it.spec != null })
        return reply.copy(extras = reply.extras + ("offline" to true))
    }

    // ================================================================================================ delivery
    private suspend fun deliver(reply: AssistantReply, origin: Origin, lock: LockState): AssistantReply {
        val shown = lockPolicy.redact(reply, lock)
        _events.emit(EngineEvent.AssistantSaid(shown, origin))
        _events.emit(EngineEvent.Activity(shown.icon, shown.text.take(90), shown.ok))
        val wantSpeech = shown.speak && !muted() && shown.kind != ReplyKind.INFO && when (origin) {
            Origin.VOICE, Origin.WAKE -> true
            Origin.ISLAND -> services.settings.flag(Keys.ISLAND_SPEAK, false) || services.settings.flag(Keys.SPEAK_REPLIES, false)
            Origin.SCHEDULED, Origin.NOTIFICATION, Origin.REMOTE -> false
            else -> services.settings.flag(Keys.SPEAK_REPLIES, false)
        }
        if (wantSpeech) {   // [shown] is already redacted when the phone is locked, so speaking it never reads out personal text
            _state.value = EngineState.SPEAKING
            try {
                if (!speak(shown.text, SpeechChannel.REPLY)) notice("tts", NoticeLevel.WARN, "Voice output", "I couldn't speak that reply. Check the volume and the text-to-speech settings.", 300_000)
            } finally {
                _state.value = EngineState.IDLE
            }
        } else _state.value = EngineState.IDLE
        return shown
    }

    private suspend fun speak(text: String, channel: SpeechChannel): Boolean = speechGate.withLock {
        try {
            services.speaker.speak(text, channel)
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            services.log.w("Engine", "speech failed: ${e.javaClass.simpleName}")
            false
        }
    }

    private fun muted() = services.settings.flag(Keys.VOICE_MUTED, false)

    private fun notice(key: String, level: NoticeLevel, title: String, message: String, everyMs: Long) {
        val now = services.clock.nowMs()
        val last = synchronized(noteTimes) { noteTimes[key] ?: 0L }
        if (now - last >= everyMs) {
            synchronized(noteTimes) { noteTimes[key] = now }
            _events.tryEmit(EngineEvent.Notice(level, title, message))
        }
    }

    private fun llmFailure(e: LlmException): AssistantReply {
        val icon = when (e.kind) { LlmErrorKind.NETWORK -> "wifi-off"; LlmErrorKind.AUTH, LlmErrorKind.NO_KEY -> "key"; LlmErrorKind.ACCESS -> "lock"; else -> "alert" }
        val missing = if (e.kind == LlmErrorKind.NO_KEY || e.kind == LlmErrorKind.AUTH) listOf(Requirement.API_KEY) else emptyList()
        notice("ai-err", if (e.kind == LlmErrorKind.RATE || e.kind == LlmErrorKind.NETWORK) NoticeLevel.WARN else NoticeLevel.ERROR, "AI unavailable", e.userMessage, 30_000)
        return AssistantReply.error(e.userMessage, icon, missing, T.actionsFor(missing)).copy(extras = mapOf("ai_error" to e.kind.name.lowercase()))
    }

    // ================================================================================================ images finishing later
    private suspend fun onImageEvent(ev: ImageEvent) {
        _events.emit(EngineEvent.Image(ev))
        when (ev.type) {
            ImageEventType.DONE -> {
                val files = ev.files
                val text = if (files.size == 1) "Your image is ready." else "Your ${files.size} images are ready."
                val reply = AssistantReply(
                    text, icon = "image", speak = true,
                    card = Card("images", "Image ready", ev.prompt.take(100), "image", items = files.map { CardItem(it.name, it.uri) }, fields = mapOf("job" to ev.jobId)),
                    actions = files.take(1).map { UiAction("Open", ActionType.OPEN_FILE, mapOf("uri" to it.uri, "mime" to it.mime, "name" to it.name)) },
                )
                announce(reply)
            }
            ImageEventType.ERROR -> announce(AssistantReply.error(ev.message.ifBlank { "The image couldn't be created." }, "image"))
            else -> {}
        }
    }

    companion object {
        const val DUPLICATE_MS = 1500L
    }
}
