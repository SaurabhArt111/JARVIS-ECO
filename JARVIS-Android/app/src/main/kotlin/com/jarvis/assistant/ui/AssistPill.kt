package com.jarvis.assistant.ui

import android.app.Activity
import android.view.Gravity
import android.view.View
import android.widget.FrameLayout
import com.jarvis.assistant.R
import com.jarvis.assistant.di.AppContainer
import com.jarvis.assistant.live.LiveBarView
import com.jarvis.assistant.ui.kit.Themes
import com.jarvis.assistant.voice.VoiceEvent
import com.jarvis.core.engine.EngineState
import com.jarvis.core.model.Origin
import com.jarvis.core.model.Requirement
import com.jarvis.core.ports.PermState
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeoutOrNull

/**
 * The assistant as it opens from a long press on Power / Home (v1.1): no sheet and no dimmed background, only the glowing pill at the bottom
 * (the same bar as JARVIS Live) with what you say and the last few answers above it. It listens straight away, answers out loud, listens once
 * more for a follow-up, and closes by itself when the conversation is over. Tap outside, ✕ or swipe down to close; "+" opens the full chat.
 */
class AssistPill(private val activity: Activity, private val c: AppContainer, private val scope: CoroutineScope, private val onDismiss: () -> Unit,
                 private val onFullChat: () -> Unit) : LiveBarView.Listener {
    private val pal = Themes.palette(activity, c.settings)
    val view = LiveBarView(activity, pal.accent, pal.accent2, com.jarvis.assistant.ui.kit.Orbs.forPill(c.settings)).also { it.listener = this; it.setChipLabel(activity.getString(R.string.assist_full_chat)) }
    private val turns = ArrayList<Pair<Boolean, String>>()
    private var loop: Job? = null

    /** The root to put in the activity: transparent, closes on a tap outside the bar. */
    fun root(): View = FrameLayout(activity).apply {
        setOnClickListener { close() }
        addView(view, FrameLayout.LayoutParams(FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.WRAP_CONTENT, Gravity.BOTTOM).apply {
            val maxW = (560 * activity.resources.displayMetrics.density).toInt()
            if (activity.resources.displayMetrics.widthPixels > maxW) { width = maxW; gravity = Gravity.BOTTOM or Gravity.CENTER_HORIZONTAL }
        })
        view.isClickable = true
        setOnApplyWindowInsetsListener { v, insets ->
            @Suppress("DEPRECATION") val bottom = insets.systemWindowInsetBottom
            v.setPadding(0, 0, 0, bottom)
            insets
        }
    }

    fun start() {
        if (loop?.isActive == true) return
        loop = scope.launch {
            // v1.3: a failure in one turn ends the conversation politely instead of closing the app
            try { converse() } catch (e: CancellationException) { throw e } catch (e: Exception) {
                c.appLog.w("Assist", "conversation stopped (${e.javaClass.simpleName})")
                view.setLevel(0f)
                view.setPhase(LiveBarView.Phase.IDLE, activity.getString(R.string.svc_failed))
            }
        }
    }

    fun stop() { loop?.cancel(); loop = null; c.engine.setListening(false) }

    private suspend fun converse() {
        var followUps = 0
        while (true) {
            val heard = listen()
            if (heard == null) {
                // v1.4.2: never close by itself once something was said - the answer stays until you close it (✕, tap outside, back)
                view.setPhase(LiveBarView.Phase.IDLE, activity.getString(if (turns.isEmpty()) R.string.live_idle else R.string.assist_tap_mic))
                if (turns.isNotEmpty() && c.settings.flag("AssistAutoClose", false)) { delay(400); close() }
                return
            }
            turns.add(true to heard)
            view.setHistory(turns)
            view.setPhase(LiveBarView.Phase.THINKING, null)
            val reply = try { c.engine.submit(heard, Origin.VOICE, c.lockState.read()) } catch (e: CancellationException) { throw e } catch (e: Exception) { null }
            turns.add(false to (reply?.text ?: activity.getString(R.string.svc_failed)))
            view.setHistory(turns)
            view.setPhase(LiveBarView.Phase.SPEAKING, null)
            withTimeoutOrNull(60_000) { delay(300); c.engine.state.first { it != EngineState.SPEAKING && it != EngineState.THINKING } }
            val asked = reply?.text?.trimEnd()?.endsWith("?") == true
            if (!asked && followUps >= 1) {
                view.setPhase(LiveBarView.Phase.IDLE, activity.getString(R.string.assist_tap_mic))
                if (c.settings.flag("AssistAutoClose", false)) { delay(5_000); close() }
                return
            }
            followUps++
            delay(250)
        }
    }

    private suspend fun listen(): String? {
        if (c.permissions.state(Requirement.MICROPHONE) != PermState.GRANTED) { view.setText(activity.getString(R.string.live_need_mic)); return null }
        c.speaker.stop()
        var heard: String? = null
        view.setPhase(LiveBarView.Phase.LISTENING, null)
        c.engine.setListening(true)
        try {
            withTimeoutOrNull(20_000) {
                c.voice.listenOnce().collect { e ->
                    when (e) {
                        is VoiceEvent.Level -> view.setLevel(e.value)
                        is VoiceEvent.Partial -> view.setHistory(turns + (true to e.text))
                        is VoiceEvent.Final -> heard = e.text
                        is VoiceEvent.Failed -> view.setPhase(LiveBarView.Phase.IDLE, e.message)
                        else -> {}
                    }
                }
            }
        } finally { c.engine.setListening(false); view.setLevel(0f) }
        return heard?.trim()?.takeIf { it.isNotEmpty() }
    }

    // ---- LiveBarView.Listener
    override fun onMic() { if (loop?.isActive == true) { stop(); c.engine.cancel(); c.speaker.stop(); view.setPhase(LiveBarView.Phase.IDLE, activity.getString(R.string.live_paused)) } else start() }
    override fun onPlus() = onFullChat()
    override fun onOpenChat() = onFullChat()
    override fun onClose() = close()

    // v1.3.2: the constructor callback used to be called `onClose` too, so `onClose()` here called the Listener override, which called
    // close() again - an endless loop and a StackOverflowError the moment the pill closed. Renamed, and closing happens once.
    private var closed = false
    private fun close() {
        if (closed) return
        closed = true
        stop(); c.engine.cancel(); c.speaker.stop(); onDismiss()
    }
}
