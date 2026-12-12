package com.jarvis.core.tools.impl

import com.jarvis.core.model.ActionType
import com.jarvis.core.model.AssistantReply
import com.jarvis.core.model.Card
import com.jarvis.core.model.CardItem
import com.jarvis.core.model.Outcome
import com.jarvis.core.model.ReplyKind
import com.jarvis.core.model.Requirement
import com.jarvis.core.model.UiAction
import com.jarvis.core.ports.ContactMatch
import com.jarvis.core.ports.MessagingApp
import com.jarvis.core.ports.NotificationInfo
import com.jarvis.core.ports.Services
import com.jarvis.core.tools.Args
import com.jarvis.core.tools.Capability
import com.jarvis.core.tools.LockClass
import com.jarvis.core.tools.Tool
import com.jarvis.core.tools.ToolContext
import com.jarvis.core.tools.ToolSpec

/** Finds who the user means (contact name or a number) and, when it's ambiguous, asks through [com.jarvis.core.engine.Dialog] instead of guessing. */
internal object ContactFlow {
    private val NUMBER = Regex("^\\+?[\\d\\s().-]{3,}$")

    fun looksLikeNumber(s: String) = NUMBER.matches(s.trim()) && s.count { it.isDigit() } >= 3

    private fun question(text: String, labels: List<String>, kind: String): AssistantReply =
        AssistantReply(
            text, kind = ReplyKind.CHAT, icon = "help-circle",
            card = Card("choice", "Which one?", icon = "users", items = labels.mapIndexed { i, l -> CardItem("${i + 1}. $l") }),
            actions = labels.mapIndexed { i, l -> UiAction(l, ActionType.CHOOSE, mapOf("answer" to (i + 1).toString())) },
            sensitive = true, extras = mapOf("expect_reply" to true, "question" to true, "pending" to kind),
        )

    /** A local match this sure is used as it is; anything weaker may get the optional AI name check and a "did you mean" question. */
    private const val CONFIDENT = 0.90

    /**
     * Resolves [who] and calls [onChosen] with (display name, number).
     *  1. The phone's own matching (spelling, nicknames, and SOUND: "Dhruv bindori" finds "Dhruv Indori").
     *  2. If that is not sure, an optional AI second opinion picks among a few similar-sounding names (nothing else is sent; see [com.jarvis.core.ports.ContactNameChecker]).
     *  3. Several equally good contacts, or only sound-alikes: ask which one instead of guessing.
     */
    suspend fun resolve(who: String, ctx: ToolContext, verbLabel: String, onChosen: suspend (String, String) -> Outcome): Outcome {
        val svc = ctx.services
        if (looksLikeNumber(who)) return onChosen(who.trim(), who.filter { it.isDigit() || it == '+' })
        val res = svc.contacts.search(who, 5)
        if (res.missing.isNotEmpty()) return T.failed(com.jarvis.core.ports.ActionResult(false, "I need permission to read your contacts before I can find $who.", res.missing), "", "users")
        res.error?.let { return T.fail(it, "users") }

        var matches = res.matches
        var didYouMean = false
        if ((matches.isEmpty() || res.bestScore < CONFIDENT) && res.suggestions.isNotEmpty()) {
            val picked = aiPick(who, res.suggestions, ctx)
            if (picked.isNotEmpty()) matches = picked
            else if (matches.isEmpty()) { matches = res.suggestions.take(3); didYouMean = true }
        }
        if (matches.isEmpty()) return T.fail("I couldn't find “$who” in your contacts, so I didn't $verbLabel anyone.", "users")
        if (matches.size == 1 && !didYouMean) return pickNumber(matches[0], ctx, onChosen)
        val labels = matches.map { it.displayName }
        ctx.dialog.ask("contact") { answer -> choose(answer, matches, labels, ctx, onChosen, retry = true).reply }
        val q = if (didYouMean) "I couldn't find “$who” exactly. Did you mean ${labels.mapIndexed { i, l -> "${i + 1}) $l" }.joinToString(", ")}? Say the number."
        else "I found ${matches.size} contacts named like that: ${labels.mapIndexed { i, l -> "${i + 1}) $l" }.joinToString(", ")}. Which one?"
        return Outcome(true, "ASKED THE USER which contact they mean; nothing has been done yet. Do not say anything was $verbLabel.",
            question(q, labels, "contact"), verified = false)
    }

    /** The AI's pick among [candidates] (names only), or empty when the check is off, not allowed right now, fails or finds nobody. */
    private suspend fun aiPick(who: String, candidates: List<ContactMatch>, ctx: ToolContext): List<ContactMatch> {
        val svc = ctx.services
        val checker = svc.contactChecker ?: return emptyList()
        if (!svc.settings.flag(com.jarvis.core.settings.Keys.CONTACT_AI_CHECK, true)) return emptyList()
        if (!svc.settings.flag(com.jarvis.core.settings.Keys.AI_SHARE_PERSONAL, true)) return emptyList()   // the user asked that personal details stay on the phone
        if (ctx.lock.protectPersonalData) return emptyList()                                               // locked phone: nothing leaves it
        val names = candidates.map { it.displayName }.distinct().take(8)
        val chosen = try { checker.choose(who, names) } catch (e: kotlinx.coroutines.CancellationException) { throw e } catch (e: Exception) { return emptyList() }
        val keep = chosen.map { it.trim().lowercase() }.toSet()
        return candidates.filter { it.displayName.trim().lowercase() in keep }.distinctBy { it.id }
    }

    private suspend fun choose(
        answer: String, matches: List<ContactMatch>, labels: List<String>, ctx: ToolContext, onChosen: suspend (String, String) -> Outcome, retry: Boolean,
    ): Outcome {
        val i = T.pickIndex(answer, labels)
        if (i == null) {
            if (retry) {
                ctx.dialog.ask("contact") { a2 -> choose(a2, matches, labels, ctx, onChosen, retry = false).reply }
                return Outcome(true, "asked again", question("Sorry, which one? Say the number: ${labels.mapIndexed { n, l -> "${n + 1}) $l" }.joinToString(", ")}.", labels, "contact"))
            }
            return Outcome(true, "dropped", AssistantReply.chat("Okay, I've left it. Nothing was done.", "x"))
        }
        return pickNumber(matches[i], ctx, onChosen)
    }

    private suspend fun pickNumber(c: ContactMatch, ctx: ToolContext, onChosen: suspend (String, String) -> Outcome): Outcome {
        val nums = c.numbers.distinctBy { it.number.filter { ch -> ch.isDigit() } }
        if (nums.isEmpty()) return T.fail("${c.displayName} has no phone number saved.", "users")
        if (nums.size == 1) return onChosen(c.displayName, nums[0].number)
        nums.firstOrNull { it.primary }?.let { return onChosen(c.displayName, it.number) }
        val labels = nums.map { "${it.label.ifBlank { "Number" }}: ${it.number}" }
        ctx.dialog.ask("number") { answer ->
            val i = T.pickIndex(answer, labels + nums.map { it.label })?.let { it % nums.size }
            if (i == null) AssistantReply.chat("Okay, I've left it. Nothing was done.", "x") else onChosen(c.displayName, nums[i].number).reply
        }
        return Outcome(true, "ASKED THE USER which of ${c.displayName}'s numbers to use; nothing has been done yet.",
            question("${c.displayName} has ${nums.size} numbers: ${labels.mapIndexed { i, l -> "${i + 1}) $l" }.joinToString(", ")}. Which one?", labels, "number"))
    }
}

// ===================================================================================================== message
class MessageTool : Tool {
    override val spec = ToolSpec(
        "message",
        "Prepare a WhatsApp, Telegram or SMS message: opens the chat with the text already typed. The user presses send — nothing is sent automatically. " +
            "Only when the user clearly asked, with who and what.",
        mapOf("app" to T.p("whatsapp | telegram | sms", enum = listOf("whatsapp", "telegram", "sms")), "to" to T.p("Contact name or phone number"), "text" to T.p("Message")),
        listOf("to", "text"), Capability.COMMUNICATION, LockClass.CONSEQUENTIAL, needs = emptyList(),
    )

    override suspend fun execute(args: Args, ctx: ToolContext): Outcome {
        val svc = ctx.services
        val appName = args.str("app", "service", default = "whatsapp").lowercase()
        val app = when {
            appName.contains("tele") -> MessagingApp.TELEGRAM
            appName.contains("sms") || appName.contains("text") || appName.contains("message") -> MessagingApp.SMS
            else -> MessagingApp.WHATSAPP
        }
        val who = args.str("to", "contact", "recipient")
        val text = args.str("text", "message")
        if (who.isEmpty() || text.isEmpty()) return T.fail("Tell me who to message and what to say.", "send")
        val label = when (app) { MessagingApp.WHATSAPP -> "WhatsApp"; MessagingApp.TELEGRAM -> "Telegram"; MessagingApp.SMS -> "your messages app" }
        if (!svc.messaging.isAvailable(app)) return T.fail("$label isn't installed on this phone, so I can't prepare that message.", "send", listOf())
        return ContactFlow.resolve(who, ctx, "message") { name, number ->
            val r = svc.messaging.openChat(app, number, text)
            if (!r.ok) T.failed(r, "I couldn't open $label.", "send")
            else {
                ctx.dialog.noteAction("opened $label with a message to $name")
                Outcome(true, "Opened $label with the message to $name typed in. It has NOT been sent: the user must tap send. Never say it was sent.",
                    AssistantReply("Opened $label with your message to $name ready — tap send to send it.", icon = "send", sensitive = true,
                        card = Card("info", "$label to $name", text, "send")), verified = false)
            }
        }
    }
}

// ===================================================================================================== call
/** "answer" / "hang_up" when the model asked to control a call instead of placing one; null for a normal call. */
internal fun callControl(args: Args): String? = when (args.str("action").lowercase().replace(' ', '_').replace('-', '_')) {
    "answer", "answer_call", "pick_up", "accept" -> "answer"
    "hang_up", "hangup", "end", "end_call", "decline", "reject" -> "hang_up"
    else -> null
}

/** The ways "speaker" is said or misheard: speaker, speakers, speakerphone, loud speaker, speak, speaking, spiker. */
private const val SPK = """(?:loud\s*speakers?|speaker\s*phone|speakers?|speak|speaking|spiker|speeker)"""

/** "...on speaker", "with the loud speaker", "in speakerphone mode", "on loudspeaker" at the end of what was heard as a name. */
internal val SPEAKER_TAIL = Regex("""\s*[,.]?\s*\b(?:(?:on|in|with|using|over|through)\s+(?:the\s+|my\s+)?(?:$SPK|loud)(?:\s+mode)?|(?:loud\s*speakers?|speaker\s*phone)(?:\s+mode)?)\s*$""", RegexOption.IGNORE_CASE)

/** "call on speaker Mom" */
internal val SPEAKER_HEAD = Regex("""^(?:(?:on|in|with|using)\s+(?:the\s+|my\s+)?$SPK(?:\s+mode)?|(?:loud\s*speakers?|speaker\s*phone))\s*,?\s+(?:to\s+)?""", RegexOption.IGNORE_CASE)

/** Replies to "start a WhatsApp call?": yes-words, optionally followed by "call (to) <name>", or just "call <name>". */
private val WA_ANSWER = Regex("""^(?:(?:yes|yeah|yep|yup|ya|haan|han|ji|sure|ok|okay|go ahead)[ ,]*)?(?:(?:please[ ,]+)?(?:call|ring|dial)(?:\s+to)?(?:\s+.{2,60})?)?$|^(?:no|nope|nah|don'?t|cancel)$""", RegexOption.IGNORE_CASE)

class CallTool : Tool {
    override val spec = ToolSpec(
        "call", "Phone call to a contact or number. Places the call directly when JARVIS has phone permission, otherwise opens the dialer with the number ready. " +
            "service=meet opens a new Google Meet video call in the browser. action=answer answers the ringing call, action=hang_up ends the current call.",
        mapOf(
            "contact" to T.p("Contact name or phone number"), "service" to T.p("phone | whatsapp | meet (optional); whatsapp needs video=true for a video call"),
            "video" to T.p("true for a WhatsApp video call", "boolean"),
            "action" to T.p("call (default) | answer | hang_up", enum = listOf("call", "answer", "hang_up")),
            "speaker" to T.p("true to start the call on the loudspeaker (\"call Mom on speaker\")", "boolean"),
        ),
        emptyList(), Capability.COMMUNICATION, LockClass.CONSEQUENTIAL,
    )

    override suspend fun execute(args: Args, ctx: ToolContext): Outcome {
        val svc = ctx.services
        when (callControl(args)) {
            "answer" -> {
                val r = svc.calls.answerRingingCall()
                return if (r.ok) Outcome(true, r.message.ifBlank { "Asked the phone to answer the call." } + " Android does not confirm that it connected.",
                    T.reply(r.message.ifBlank { "Answering the call." }, "phone"), verified = false)
                else T.failed(r, "I couldn't answer the call.", "phone")
            }
            "hang_up" -> {
                val r = svc.calls.endCall()
                return if (r.ok) Outcome(true, r.message.ifBlank { "Asked the phone to end the call." } + " Android does not confirm that it ended.",
                    T.reply(r.message.ifBlank { "Ending the call." }, "phone"), verified = false)
                else T.failed(r, "I couldn't end the call.", "phone")
            }
        }
        val service = args.str("service", "app", default = "phone").lowercase()
        if (service.contains("meet")) {
            val r = svc.apps.openUrl("https://meet.google.com/new")
            return if (r.ok) Outcome(true, "Opened Google Meet to start a new video call. Share the link it shows.", T.reply("Opening Google Meet.", "video"), verified = r.verified)
            else T.failed(r, "I couldn't open Google Meet.", "video")
        }
        var who = args.str("contact", "to", "person", "number", "name")
        if (who.isEmpty()) return T.fail("Who should I call?", "phone")
        if (service.contains("whatsapp") || service == "wa") {
            val video = args.bool("video") == true || service.contains("video") || args.str("type").lowercase().contains("video")
            val kind = if (video) "video" else "voice"
            suspend fun place(): AssistantReply = ContactFlow.resolve(who, ctx, "call") { name, number ->
                val r = svc.calls.whatsappCall(number, name, video)
                if (r.ok) Outcome(true, r.message.ifBlank { "Started a WhatsApp $kind call to $name." }, AssistantReply(r.message.ifBlank { "WhatsApp $kind call to $name." }, icon = "phone", sensitive = true), verified = false)
                else T.failed(r, "I couldn't start the WhatsApp call.", "phone")
            }.let { it.reply ?: AssistantReply(it.note, ok = it.ok, icon = "phone") }
            // WhatsApp calls are confirmed first (a request handed over by the PC was already confirmed there)
            if (ctx.origin == com.jarvis.core.model.Origin.REMOTE || args.bool("confirmed") == true) return Outcome(true, "WhatsApp call requested.", place(), verified = false)
            // v1.4.5: "yes", "yes call", and also "yes call Rishabh Maurya" / "call Rishabh Maurya" (a corrected name) - only a plain no cancels
            ctx.dialog.ask("wa-call", answers = WA_ANSWER) { answer ->
                val a = answer.trim(' ', '.', '!', '?', ',')
                val renamed = Regex("""(?i)\b(?:call|ring|dial)\s+(?:to\s+)?(.+)$""").find(a)?.groupValues?.get(1)?.trim()
                    ?.replace(Regex("""(?i)\s+(?:on|in)\s+whats\s*app(?:\s+business)?$"""), "")
                    ?.takeIf { it.isNotBlank() && it.lowercase() !in setOf("him", "her", "them", "it") && !it.equals(who, true) && it.split(' ').size <= 4 }
                when {
                    T.isNo(a) -> AssistantReply.chat("Okay, I won't call.", "x")
                    renamed != null -> { who = renamed; place() }
                    T.isYes(a) || Regex("""(?i)^(?:yes|yeah|yep|yup|haan|ok|okay|sure)\b""").containsMatchIn(a) -> place()
                    else -> AssistantReply.chat("Okay, I won't call.", "x")
                }
            }
            val q = "Start a WhatsApp $kind call with $who? Say yes to call."
            return Outcome(true, "ASKED THE USER to confirm the WhatsApp call; nothing has been done yet. Do not say it was done.",
                AssistantReply(q, kind = com.jarvis.core.model.ReplyKind.CHAT, icon = "phone",
                    actions = listOf(UiAction("Call", ActionType.CONFIRM, mapOf("answer" to "yes")), UiAction("Cancel", ActionType.CANCEL, mapOf("answer" to "no"))),
                    extras = mapOf("expect_reply" to true, "question" to true, "pending" to "wa-call")))
        }
        // "call Mom on speaker" must not look for a contact called "Mom on speaker"
        var speaker = args.bool("speaker", "speakerphone", "loudspeaker")
        SPEAKER_TAIL.find(who)?.let { who = who.removeRange(it.range).trim(' ', ',', '.'); speaker = true }
        SPEAKER_HEAD.find(who)?.let { who = who.removeRange(it.range).trim(' ', ',', '.'); speaker = true }
        if (who.isEmpty()) return T.fail("Who should I call?", "phone")
        return ContactFlow.resolve(who, ctx, "call") { name, number ->
            val r = svc.calls.call(number, name, speaker)
            if (!r.ok) T.failed(r, "I couldn't start the call.", "phone")
            else {
                ctx.dialog.noteAction("called $name")
                val tail = if (speaker) " It was asked to start on speaker; Android does not confirm that." else ""
                Outcome(true, r.message.ifBlank { "Started the call to $name." } + " (If this only opened the dialer, the user must tap call.)" + tail,
                    AssistantReply(r.message.ifBlank { "Calling $name." }, icon = "phone", sensitive = true), verified = false)
            }
        }
    }
}

// ===================================================================================================== open_chat
/**
 * v1.4.5: "open WhatsApp chat with Priya", "open the Chhichhore group in WhatsApp" - opens the chat, nothing is called or sent.
 * A saved contact opens straight through WhatsApp's own chat link. A group (or a name that isn't a contact) has no link, so JARVIS opens
 * WhatsApp, searches the name and taps the chat - only with the accessibility service on and "Find chats in WhatsApp" allowed.
 */
class OpenChatTool : Tool {
    override val spec = ToolSpec(
        "open_chat", "Open a WhatsApp chat with a contact, or a WhatsApp group, by name. Opens only - never calls, never sends. Use this for \"open X chat\", " +
            "\"open the X group in WhatsApp\", \"go to my chat with X\".",
        mapOf("name" to T.p("Contact or group name, as said"), "group" to T.p("true when it is a group", "boolean")),
        listOf("name"), Capability.COMMUNICATION, LockClass.PERSONAL,
    )

    override suspend fun execute(args: Args, ctx: ToolContext): Outcome {
        val svc = ctx.services
        val name = args.str("name", "contact", "group", "chat", "to").trim().trim('"', '“', '”')
        if (name.isEmpty()) return T.fail("Which chat should I open?", "message")
        val group = args.bool("group") == true
        if (!group) {
            val res = try { svc.contacts.search(name, 3) } catch (e: Exception) { null }
            val best = res?.matches?.firstOrNull()
            val number = best?.let { m -> (m.numbers.firstOrNull { it.primary } ?: m.numbers.firstOrNull())?.number }
            if (best != null && number != null && (res.bestScore >= 0.9 || res.matches.size == 1)) {
                val r = svc.messaging.openChat(MessagingApp.WHATSAPP, number, "")
                if (r.ok) return Outcome(true, "Opened the WhatsApp chat with ${best.displayName}. Nothing was sent.",
                    AssistantReply("Opening your WhatsApp chat with ${best.displayName}.", icon = "message-circle"), verified = false)
            }
        }
        val r = svc.navigator.openWhatsAppChat(name)
        if (r.ok) return Outcome(true, r.message, AssistantReply(r.message, icon = "message-circle"), verified = false)
        // last resort: open WhatsApp itself and say why the chat couldn't be opened
        val wa = svc.apps.resolve("WhatsApp").firstOrNull()
        val app = wa?.let { svc.apps.launch(it) } ?: com.jarvis.core.ports.ActionResult.fail("WhatsApp isn't installed.")
        val why = r.message.ifBlank { "I couldn't open that chat." }
        return if (app.ok) Outcome(false, why, AssistantReply("Opened WhatsApp. $why", ok = false, icon = "message-circle"), verified = false)
        else T.failed(r, why, "message")
    }
}

// ===================================================================================================== read_notifications
/** v1.4.2: "who do I call the most?", "how many missed calls this week?", "how long did I talk to Mom this month?" - from the call log. */
class CallHistoryTool : Tool {
    override val spec = ToolSpec(
        "call_history", "Summarise the phone's call history: who the user calls most, missed calls, total talk time, or the calls with one person. " +
            "Needs the optional call-log permission (asked with phone calls).",
        mapOf("days" to T.p("How many days back (default 30)", "integer"), "person" to T.p("Only this person (optional)"),
            "focus" to T.p("top | missed | person | total", enum = listOf("top", "missed", "person", "total"))),
        emptyList(), Capability.COMMUNICATION, LockClass.PERSONAL, isAction = false,
    )

    private fun dur(sec: Long) = if (sec >= 3600) "${sec / 3600} h ${sec % 3600 / 60} min" else "${(sec / 60).coerceAtLeast(if (sec > 0) 1 else 0)} min"

    override suspend fun execute(args: Args, ctx: ToolContext): Outcome {
        val days = (args.int("days") ?: 30).coerceIn(1, 365)
        val st = ctx.services.contacts.callStats(days)
            ?: return T.fail("I need permission to read your call history for that (allow Phone in JARVIS's permissions).", "phone", listOf(Requirement.CALL_PHONE))
        if (st.total == 0) return T.info("No calls in the last $days days.", T.reply("No calls in the last $days days.", "phone"))
        val person = args.str("person", "contact", "name").lowercase()
        val focus = args.str("focus").lowercase().ifBlank { if (person.isNotEmpty()) "person" else "top" }
        val text = when (focus) {
            "person" -> {
                val p = st.people.firstOrNull { it.name.lowercase().contains(person) } ?: return T.info("No calls with $person in the last $days days.", T.reply("No calls with $person in the last $days days.", "phone"))
                "${p.name}: ${p.calls} call(s) in $days days (${p.outgoing} made, ${p.incoming} received, ${p.missed} missed), ${dur(p.totalSec)} in total."
            }
            "missed" -> {
                val who = st.people.filter { it.missed > 0 }.sortedByDescending { it.missed }.take(5)
                "${st.missed} missed call(s) in the last $days days" + (if (who.isNotEmpty()) ": " + who.joinToString(", ") { "${it.name} (${it.missed})" } else "") + "."
            }
            "total" -> "${st.total} calls in the last $days days, ${dur(st.totalSec)} on the phone, ${st.missed} missed."
            else -> "Your most-called in the last $days days: " + st.people.take(5).joinToString(", ") { "${it.name} (${it.calls})" } +
                ". ${st.total} calls in total, ${dur(st.totalSec)} talking."
        }
        return T.info(text, T.reply(text, "phone"))
    }
}

class ReadNotificationsTool : Tool {
    override val spec = ToolSpec(
        "read_notifications", "Read the notifications currently on the phone (newest first). Filter by app or words. Needs notification access.",
        mapOf("app" to T.p("Only this app (optional)"), "query" to T.p("Only notifications containing these words (optional)"), "limit" to T.p("How many (default 5)", "integer")),
        emptyList(), Capability.NOTIFICATIONS, LockClass.PERSONAL, isAction = false, needs = listOf(Requirement.NOTIFICATION_LISTENER),
    )

    private fun ago(ms: Long, now: Long): String {
        val m = ((now - ms) / 60_000).coerceAtLeast(0)
        return when { m < 1 -> "just now"; m < 60 -> "$m min ago"; m < 24 * 60 -> "${m / 60} h ago"; else -> "${m / (24 * 60)} d ago" }
    }

    override suspend fun execute(args: Args, ctx: ToolContext): Outcome {
        val svc = ctx.services
        if (!svc.notifications.isAccessGranted()) return T.fail("Notification access is off, so I can't see your notifications.", "bell", listOf(Requirement.NOTIFICATION_LISTENER))
        val app = args.str("app").lowercase()
        val q = args.str("query").lowercase()
        val limit = (args.int("limit") ?: 5).coerceIn(1, 10)
        val all = svc.notifications.active().filter { !it.ongoing && it.packageName != OWN_PACKAGE }
            .filter { app.isEmpty() || it.appLabel.lowercase().contains(app) }
            .filter { q.isEmpty() || (it.title + " " + it.text).lowercase().contains(q) }
            .sortedByDescending { it.postedAtMs }
        if (all.isEmpty()) return T.info("There are no matching notifications.", T.reply("You have no ${if (app.isNotEmpty() || q.isNotEmpty()) "matching " else ""}notifications.", "bell"))
        val shown = all.take(limit)
        val now = svc.clock.nowMs()
        val perApp = all.groupingBy { it.appLabel }.eachCount().entries.sortedByDescending { it.value }
        val summary = "You have ${T.plural(all.size, "notification")}: " + perApp.take(4).joinToString(", ") { "${it.value} from ${it.key}" } + "."
        fun line(i: Int, n: NotificationInfo) = "${i + 1}) ${n.appLabel} — ${n.conversation ?: n.title}: ${n.text.take(160)} (${ago(n.postedAtMs, now)}${if (n.canReply) ", can reply" else ""}) [key=${n.key}]"
        val full = summary + "\n" + shown.mapIndexed(::line).joinToString("\n")
        val redacted = "$summary They are shown on screen and are private: do not repeat their content."
        return T.info(T.modelNote(svc, full, redacted),
            T.reply(summary, "bell", Card("items", "Notifications", icon = "bell", items = shown.map { CardItem("${it.appLabel}: ${it.conversation ?: it.title}", it.text.take(120)) }), sensitive = true))
    }
}

// ===================================================================================================== reply_notification
class ReplyNotificationTool : Tool {
    override val spec = ToolSpec(
        "reply_notification",
        "Reply to a message notification through its own reply button (works for WhatsApp, SMS, Telegram ... when they offer one). The user is always asked to confirm the exact text first.",
        mapOf("text" to T.p("The reply to send"), "key" to T.p("Notification key from read_notifications (optional)"), "app" to T.p("App or sender (optional): picks the newest repliable notification from it")),
        listOf("text"), Capability.NOTIFICATIONS, LockClass.CONSEQUENTIAL, needs = listOf(Requirement.NOTIFICATION_LISTENER),
    )

    override suspend fun execute(args: Args, ctx: ToolContext): Outcome {
        val svc = ctx.services
        val text = args.str("text", "message", "reply")
        if (text.isEmpty()) return T.fail("What should the reply say?", "send")
        if (!svc.notifications.isAccessGranted()) return T.fail("Notification access is off, so I can't reply to notifications.", "bell", listOf(Requirement.NOTIFICATION_LISTENER))
        val key = args.str("key")
        val who = args.str("app", "to", "sender").lowercase()
        val candidates = svc.notifications.active().filter { it.canReply }.sortedByDescending { it.postedAtMs }
        val target = when {
            key.isNotEmpty() -> candidates.firstOrNull { it.key == key }
            who.isNotEmpty() -> candidates.firstOrNull { it.appLabel.lowercase().contains(who) || (it.conversation ?: it.title).lowercase().contains(who) }
            else -> candidates.firstOrNull()
        } ?: return T.fail("I can't see a notification that offers a quick reply${if (who.isNotEmpty()) " from $who" else ""}.", "send")
        val name = target.conversation ?: target.title
        val q = "Send this reply to $name on ${target.appLabel}: “$text”? Say yes to send it."
        ctx.dialog.ask("confirm-reply", answers = T.AFFIRM) { answer ->
            when {
                T.isYes(answer) -> {
                    val r = svc.notifications.quickReply(target.key, text)
                    if (r.ok) {
                        ctx.dialog.noteAction("replied to $name on ${target.appLabel}")
                        AssistantReply("I handed your reply to ${target.appLabel}'s quick-reply button. I can't see a delivery confirmation, so check the chat if it matters.", icon = "send", sensitive = true)
                    } else AssistantReply.error(r.message.ifBlank { "That reply didn't go through." }, "send", r.missing, T.actionsFor(r.missing))
                }
                else -> AssistantReply.chat("Okay, I didn't send anything.", "x")
            }
        }
        return Outcome(true, "ASKED THE USER to confirm the reply to $name; nothing has been sent yet. Do not say it was sent.",
            AssistantReply(q, kind = ReplyKind.CHAT, icon = "send", sensitive = true,
                card = Card("info", "Reply to $name", text, "send"),
                actions = listOf(UiAction("Send", ActionType.CONFIRM, mapOf("answer" to "yes")), UiAction("Don't send", ActionType.CANCEL, mapOf("answer" to "no"))),
                extras = mapOf("expect_reply" to true, "question" to true, "pending" to "confirm-reply")))
    }
}
