package com.jarvis.assistant.island

import android.content.Context
import android.content.Intent
import android.graphics.PixelFormat
import android.os.Build
import android.os.SystemClock
import android.view.Gravity
import android.view.WindowManager
import com.jarvis.assistant.R
import com.jarvis.assistant.di.AppContainer
import com.jarvis.assistant.platform.AppForeground
import com.jarvis.assistant.platform.Intents
import com.jarvis.assistant.service.AssistantBus
import com.jarvis.assistant.service.ShowState
import com.jarvis.assistant.voice.VoiceEvent
import com.jarvis.assistant.ui.AssistantActivity
import com.jarvis.assistant.ui.kit.MainThread
import com.jarvis.assistant.ui.kit.Themes
import com.jarvis.core.island.CueKind
import com.jarvis.core.island.IslandConfig
import com.jarvis.core.island.IslandGeometry
import com.jarvis.core.island.IslandInput
import com.jarvis.core.island.IslandInputs
import com.jarvis.core.island.IslandMode
import com.jarvis.core.island.IslandPlacement
import com.jarvis.core.island.IslandPosition
import com.jarvis.core.island.IslandShape
import com.jarvis.core.island.IslandReducer
import com.jarvis.core.island.IslandUiState
import com.jarvis.core.island.RectPx
import com.jarvis.core.model.ActionType
import com.jarvis.core.model.AssistantReply
import com.jarvis.core.model.Origin
import com.jarvis.core.model.UiAction
import com.jarvis.core.settings.Keys
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeoutOrNull
import kotlin.math.roundToInt

/**
 * Connects the engine and the voice service to the overlay window: it feeds their events through the (unit-tested) [IslandReducer], places the result with
 * [IslandGeometry] using the cutout information from [CutoutDetector], and adds / updates / removes the [IslandView] window. When nothing is shown the window is
 * REMOVED, so an invisible overlay can never swallow touches. Must run on the main thread.
 *
 * [windowContext] should be a window context for TYPE_APPLICATION_OVERLAY on API 30+ (so metrics follow folding); on API 29 the service itself.
 */
class IslandController(private val service: Context, private val c: AppContainer, private val windowContext: Context) : IslandView.Listener, IslandChatPanel.Listener {
    private val wm: WindowManager = windowContext.getSystemService(WindowManager::class.java)
    private val scope = CoroutineScope(SupervisorJob() + MainThread + c.appLog.coroutineHandler)
    private val reducer = IslandReducer(
        collapseMs = { c.settings.int(Keys.ISLAND_COLLAPSE_SECONDS, 4).coerceIn(2, 20) * 1000L },
        alwaysVisible = { c.settings.flag(Keys.ISLAND_ALWAYS_VISIBLE, true) },
        lockedText = service.getString(R.string.svc_locked_reply),
        lockedReminderText = service.getString(R.string.notif_reminder_title),
    )

    private var state = IslandUiState()
    private var view: IslandView? = null
    private var lp: WindowManager.LayoutParams? = null
    private var winRect: RectPx? = null
    private var display: DisplayInfo? = null
    private var tickJob: Job? = null
    private var shrinkJob: Job? = null
    private var moveJob: Job? = null
    private var dragStartX = 0
    private var dragStartY = 0
    private var lastExpanded = false
    private var previewUntilMs = 0L

    // the swipe-down mini chat
    private var chat: IslandChatPanel? = null
    private var chatLp: WindowManager.LayoutParams? = null
    private var chatJob: Job? = null
    private var micJob: Job? = null

    // ------------------------------------------------------------------------------------------------ life cycle
    fun start() {
        scope.launch { c.engine.state.collect { dispatch(IslandInput.Engine(it)) } }
        scope.launch { c.engine.events.collect { dispatch(IslandInput.Event(it)) } }
        scope.launch {
            AssistantBus.requests.collect { r ->
                val kind = when (r.state) { ShowState.LISTENING -> CueKind.LISTENING; ShowState.HEARD -> CueKind.HEARD; ShowState.DONE -> CueKind.DONE; ShowState.FAILED -> CueKind.FAILED }
                dispatch(IslandInput.Cue(kind, r.text, r.locked))
            }
        }
        scope.launch { AssistantBus.levels.collect { dispatch(IslandInput.Level(it)) } }
        // step aside while JARVIS itself is on screen (setting), come back when it is left
        scope.launch { AppForeground.visible.collect { if (c.settings.flag(Keys.ISLAND_HIDE_IN_APP, false)) render(animate = false) } }
    }

    fun stop() {
        scope.cancel()
        closeChat()
        detach()
        c.appLog.i("Island", "controller stopped")
    }

    /** The display, window insets or settings changed: read everything again and re-place. */
    fun relayout() {
        display = null
        render(animate = false)
    }

    /** Shows a short sample so the user can judge position and size. */
    fun preview() { previewUntilMs = SystemClock.elapsedRealtime() + 7_000; dispatch(IslandInput.Preview(service.getString(R.string.island_preview_text))) }

    // ------------------------------------------------------------------------------------------------ state
    private fun dispatch(input: IslandInput) {
        val lock = c.lockState.read()
        var s = if (state.locked != lock.protectPersonalData && input !is IslandInput.Cue) state.copy(locked = lock.protectPersonalData) else state
        s = reducer.reduce(s, input, SystemClock.elapsedRealtime())
        if (input is IslandInput.Level && s.copy(level = state.level) == state) { // only the loudness moved: redraw, don't re-place
            state = s
            view?.updateState(s)
            return
        }
        val changed = s != state
        val modeChanged = s.mode != state.mode || s.expanded != state.expanded
        state = s
        if (changed) render(animate = true, relayoutWindow = modeChanged)
        ensureTicker()
    }

    private fun ensureTicker() {
        if (!reducer.needsTick(state) || tickJob?.isActive == true) return
        tickJob = scope.launch {
            while (reducer.needsTick(state)) { delay(500); dispatch(IslandInput.Tick) }
        }
    }

    // ------------------------------------------------------------------------------------------------ window
    private fun config(): IslandConfig = IslandConfig(
        IslandPosition.fromSetting(c.settings.get(Keys.ISLAND_POSITION)),
        c.settings.int(Keys.ISLAND_OFFSET_X, 0).toFloat(), c.settings.int(Keys.ISLAND_OFFSET_Y, 0).toFloat(),
        c.settings.int(Keys.ISLAND_SIZE, 100),
        followDevice = c.settings.flag(Keys.ISLAND_FOLLOW_ROTATION, true),
        shape = currentShape(),
        ringGapDp = c.settings.int(Keys.ISLAND_RING_GAP, 3).toFloat(),
        ringNudgeXdp = c.settings.int(Keys.ISLAND_RING_X, 0).toFloat(),
        ringNudgeYdp = c.settings.int(Keys.ISLAND_RING_Y, 0).toFloat(),
    )

    /** The style the user picked; RING shows only at rest, any activity opens the full island (v1.1). */
    private fun currentShape(): IslandShape {
        val chosen = IslandShape.fromSetting(c.settings.get(Keys.ISLAND_STYLE, "ring"))
        return if (chosen == IslandShape.RING && (state.mode != IslandMode.IDLE || state.expanded || chat != null)) IslandShape.PILL else chosen
    }

    private fun place(expanded: Boolean, cfg: IslandConfig = config()): IslandPlacement {
        val info = display ?: CutoutDetector.read(windowContext, view).also { display = it }
        return IslandGeometry.place(IslandInputs(info.width, info.height, info.density, info.rotation, info.statusBar, info.insets, info.cutouts, cfg, expanded,
            lenses = info.lenses))
    }

    private fun render(animate: Boolean, relayoutWindow: Boolean = true) {
        val s = state
        if (s.mode == IslandMode.HIDDEN || hiddenBehindApp()) { detach(); return }
        val cfg = config()
        val p = place(s.expanded, cfg)
        val v = view ?: attach(p)
        if (v == null) return
        v.shape = cfg.shape
        val shrinking = lastExpanded && !s.expanded
        lastExpanded = s.expanded
        val win = winRect ?: p.hit
        if (shrinking || shrinkJob?.isActive == true && !s.expanded) {
            // Keep the large window until the collapse animation has finished, then shrink it once. Renders that arrive meanwhile (a level, a new line of
            // text) only redraw inside the large window instead of resizing it mid-animation, which is what made the island flicker and jump.
            v.bind(s, p, win, animate)
            if (shrinking) {
                shrinkJob?.cancel()
                shrinkJob = scope.launch {
                    delay(SHRINK_DELAY_MS)
                    val now = place(state.expanded)
                    if (!state.expanded && view != null) { applyWindow(now); view?.bind(state, now, now.hit, animate = false) }
                }
            }
        } else {
            shrinkJob?.cancel()
            if (winRect != p.hit) applyWindow(p)          // grow first (the view keeps the pill where it was), then animate inside the new window
            v.bind(s, p, winRect ?: p.hit, animate)
        }
    }

    /** JARVIS is on screen and the user asked the island not to cover it (a settings preview is always allowed to show). */
    private fun hiddenBehindApp(): Boolean =
        c.settings.flag(Keys.ISLAND_HIDE_IN_APP, false) && AppForeground.activityVisible && chat == null && state.mode == IslandMode.IDLE &&
            SystemClock.elapsedRealtime() > previewUntilMs

    private fun params(p: IslandPlacement): WindowManager.LayoutParams = WindowManager.LayoutParams(
        p.hit.width, p.hit.height, WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
        WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN or
            WindowManager.LayoutParams.FLAG_LAYOUT_NO_LIMITS or WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL,
        PixelFormat.TRANSLUCENT,
    ).apply {
        gravity = Gravity.TOP or Gravity.START
        x = p.hit.left
        y = p.hit.top
        layoutInDisplayCutoutMode = if (Build.VERSION.SDK_INT >= 30) WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_ALWAYS else WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_SHORT_EDGES
        title = "JARVIS island"
    }

    private fun attach(p: IslandPlacement): IslandView? {
        val accent = Themes.palette(service, c.settings).accent
        val v = IslandView(windowContext, accent)
        v.listener = this
        val params = params(p)
        return try {
            wm.addView(v, params)
            view = v; lp = params; winRect = p.hit
            AppForeground.overlayShown = true
            // On API 29 (and right after adding) the cutout is only known once the view has insets: re-read when they arrive, and only re-place if they differ.
            v.setOnApplyWindowInsetsListener { _, insets ->
                v.post {
                    val fresh = CutoutDetector.read(windowContext, v)
                    if (fresh != display) { display = fresh; render(animate = false) }
                }
                insets
            }
            v
        } catch (e: Exception) {
            // BadTokenException / SecurityException: the permission was taken away, or the display went away
            c.appLog.w("Island", "could not add the overlay (${e.javaClass.simpleName})")
            state = IslandUiState()
            null
        }
    }

    private fun applyWindow(p: IslandPlacement) {
        val v = view ?: return
        val params = lp ?: return
        params.x = p.hit.left; params.y = p.hit.top; params.width = p.hit.width; params.height = p.hit.height
        try { wm.updateViewLayout(v, params); winRect = p.hit } catch (e: Exception) { c.appLog.w("Island", "could not move the overlay (${e.javaClass.simpleName})") }
    }

    private fun detach() {
        shrinkJob?.cancel(); moveJob?.cancel()
        val v = view ?: run { AppForeground.overlayShown = false; return }
        view = null; lp = null; winRect = null; lastExpanded = false
        try { wm.removeViewImmediate(v) } catch (_: Exception) { }
        AppForeground.overlayShown = false
    }

    // ------------------------------------------------------------------------------------------------ IslandView.Listener
    override fun onTap() = dispatch(IslandInput.Tap)

    override fun onTalk() { openChat(listen = true); dispatch(IslandInput.Close) }

    /** v1.4.4: Type opens the mini chat right under the island (or the app, if the mini chat is switched off). */
    override fun onType() {
        if (c.settings.flag(Keys.ISLAND_SWIPE_CHAT, true)) openMiniChat() else { openChat(listen = false); dispatch(IslandInput.Close) }
    }

    override fun onOpen() { openChat(listen = false); dispatch(IslandInput.Close) }

    override fun onPullStart() {
        if (state.expanded) return
        shrinkJob?.cancel()
        val compact = place(false); val big = place(true)
        applyWindow(big)
        view?.beginPull(compact, big, winRect ?: big.hit)
    }

    override fun onPullEnd(commit: Boolean) {
        if (view == null) return
        if (commit) {
            if (!state.expanded) dispatch(IslandInput.Tap) else render(animate = true)       // the card settles from where the finger let go
        } else {
            lastExpanded = true                                                               // springs back, then the window shrinks again
            render(animate = true)
        }
    }

    private fun openChat(listen: Boolean) {
        // The overlay is a visible window, which is what lets Android 10+ start an activity from here.
        val i = Intent().setClassName(service.packageName, Intents.ASSISTANT_ACTIVITY).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            .putExtra(AssistantActivity.EXTRA_LISTEN, listen)
        try { service.startActivity(i) } catch (e: Exception) { c.appLog.w("Island", "could not open the chat (${e.javaClass.simpleName})") }
    }

    // ------------------------------------------------------------------------------------------------ swipe-down mini chat
    override fun onSwipeDown() {
        if (!c.settings.flag(Keys.ISLAND_SWIPE_CHAT, true)) return
        openMiniChat()
    }

    private fun openMiniChat() {
        if (chat != null) { chat?.focusInput(); return }
        if (!android.provider.Settings.canDrawOverlays(service)) return
        val info = display ?: CutoutDetector.read(windowContext, view).also { display = it }
        val d = info.density
        val margin = (12 * d).toInt()
        val width = minOf(info.width - 2 * margin, (420 * d).toInt())
        val top = (winRect?.bottom ?: place(false).hit.bottom) + (6 * d).toInt()
        val height = minOf((380 * d).toInt(), (info.height * 0.5f).toInt())
        val panel = IslandChatPanel(windowContext, Themes.palette(service, c.settings).accent)
        panel.listener = this
        val params = WindowManager.LayoutParams(
            width, height, WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
            // focusable (no FLAG_NOT_FOCUSABLE) so the keyboard works; touches outside are reported so a tap elsewhere closes the chat
            WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL or WindowManager.LayoutParams.FLAG_WATCH_OUTSIDE_TOUCH or WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN,
            PixelFormat.TRANSLUCENT,
        ).apply {
            gravity = Gravity.TOP or Gravity.START
            x = (info.width - width) / 2
            y = top
            softInputMode = WindowManager.LayoutParams.SOFT_INPUT_ADJUST_PAN
            title = "JARVIS island chat"
        }
        try {
            wm.addView(panel, params)
        } catch (e: Exception) {
            c.appLog.w("Island", "could not open the chat panel (${e.javaClass.simpleName})")
            return
        }
        chat = panel; chatLp = params
        AppForeground.overlayShown = true
        dispatch(IslandInput.Close)  // collapse the pill's own card, if it was open
        panel.focusInput()
    }

    private fun closeChat() {
        micJob?.cancel(); micJob = null
        chatJob?.cancel(); chatJob = null
        val p = chat ?: return
        chat = null; chatLp = null
        try { p.context.getSystemService(android.view.inputmethod.InputMethodManager::class.java)?.hideSoftInputFromWindow(p.windowToken, 0) } catch (_: Exception) { }
        try { wm.removeViewImmediate(p) } catch (_: Exception) { }
        c.engine.setListening(false)
        AppForeground.overlayShown = view != null
        render(animate = false)
    }

    override fun onClose() = if (chat != null) closeChat() else dispatch(IslandInput.Close)

    override fun onOpenApp() { closeChat(); openChat(listen = false) }

    override fun onSend(text: String) {
        val panel = chat ?: return
        micJob?.cancel(); panel.setListening(false)
        panel.addUser(text)
        panel.showThinking()
        chatJob?.cancel()
        chatJob = scope.launch {
            val lock = c.lockState.read()
            val reply: AssistantReply = try {
                c.engine.submit(text, Origin.ISLAND, lock)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                c.appLog.w("Island", "chat request failed (${e.javaClass.simpleName})")
                AssistantReply.error(service.getString(R.string.svc_failed))
            }
            // the same rule as everywhere else: on a locked phone, personal content is not shown
            val shown = if (lock.protectPersonalData && reply.sensitive) service.getString(R.string.island_chat_locked) else reply.text
            chat?.addAssistant(shown, if (lock.protectPersonalData && reply.sensitive) emptyList() else reply.actions)
        }
    }

    override fun onMic() {
        val panel = chat ?: return
        if (micJob?.isActive == true) { micJob?.cancel(); micJob = null; panel.setListening(false); c.engine.setListening(false); return }
        micJob = scope.launch {
            var heard: String? = null
            panel.setListening(true)
            c.engine.setListening(true)
            try {
                withTimeoutOrNull(25_000) {
                    c.voice.listenOnce().collect { e ->
                        when (e) {
                            is VoiceEvent.Partial -> chat?.setStatus(e.text)
                            is VoiceEvent.Final -> heard = e.text
                            is VoiceEvent.Failed -> chat?.setStatus(e.message)
                            else -> {}
                        }
                    }
                }
            } finally {
                c.engine.setListening(false)
                chat?.setListening(false)
            }
            heard?.takeIf { it.isNotBlank() }?.let { onSend(it) }
        }
    }

    override fun onAction(action: UiAction) {
        when (action.type) {
            ActionType.CHOOSE, ActionType.CONFIRM, ActionType.CANCEL -> action.payload["answer"]?.let { onSend(it) }
            else -> { closeChat(); openChat(listen = false) } // buttons that need a real screen (permissions, files, settings) open the app
        }
    }

    override fun onMoveStart() {
        val params = lp ?: return
        dragStartX = params.x; dragStartY = params.y
        if (state.expanded) dispatch(IslandInput.Tap) // drag the small pill, not the card
        moveJob?.cancel()
        moveJob = scope.launch { delay(12_000); view?.endMoveMode() } // armed (Move button) but never touched: give up
    }

    override fun onDrag(dx: Int, dy: Int) {
        val v = view ?: return
        val params = lp ?: return
        val info = display ?: return
        params.x = (dragStartX + dx).coerceIn(0, maxOf(info.width - params.width, 0))
        params.y = (dragStartY + dy).coerceIn(0, maxOf(info.height - params.height, 0))
        try { wm.updateViewLayout(v, params) } catch (_: Exception) { }
        winRect = RectPx(params.x, params.y, params.x + params.width, params.y + params.height)
    }

    override fun onDragEnd() {
        moveJob?.cancel()
        val params = lp ?: return
        val info = display ?: return
        // offsets are stored relative to where the geometry would have put the island with no offsets
        val base = place(expanded = false, cfg = config().copy(offsetXdp = 0f, offsetYdp = 0f))
        // offsets live in the phone's natural orientation, so a spot chosen in landscape is the same physical spot in portrait
        val cfgNow = config()
        val (nx, ny) = if (cfgNow.followDevice) IslandGeometry.toNaturalDelta(info.rotation, params.x - base.hit.left, params.y - base.hit.top)
                       else (params.x - base.hit.left) to (params.y - base.hit.top)
        val ox = (nx / info.density).roundToInt()
        val oy = (ny / info.density).roundToInt()
        c.settings.set(Keys.ISLAND_OFFSET_X, ox.toString())
        c.settings.set(Keys.ISLAND_OFFSET_Y, oy.toString())
        c.appLog.i("Island", "moved by the user to offset ($ox, $oy) dp")
        view?.endMoveMode()
        render(animate = false)
    }

    private companion object { const val SHRINK_DELAY_MS = 280L }
}
