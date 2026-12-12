package com.jarvis.assistant.live

import android.annotation.SuppressLint
import android.content.Context
import android.content.res.ColorStateList
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.graphics.drawable.RippleDrawable
import android.text.TextUtils
import android.util.TypedValue
import android.view.Gravity
import android.view.MotionEvent
import android.view.View
import android.widget.FrameLayout
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import com.jarvis.assistant.R
import com.jarvis.assistant.ui.kit.Icons
import kotlin.math.abs

/**
 * The Live bar (Gemini-Live style), drawn over any app:
 *
 * v1.4.4 layout:
 * ```
 *                    ( orb )                         ← the orb, no background; big and centred while there is no text
 *     (orb)┌───────────────────────────────────┐
 *          │ JARVIS · Listening…               │     ← with text the orb shrinks and docks on the card's top-left corner
 *          │ What's the weather like tomorrow? │
 *          └───────────────────────────────────┘
 *                 ( 💬 Full chat )                    ← chip
 *   ┌────────────────────────────────────────────────┐
 *   │  +     ～～～ voice line ～～～      (🎙)    ✕   │  ← the bar
 *   └────────────────────────────────────────────────┘
 * ```
 * Always dark (it floats over unknown content). The window around it is exactly as large as these views, so nothing outside them is blocked.
 * A downward swipe on the pill closes it.
 */
@SuppressLint("ViewConstructor")
class LiveBarView(ctx: Context, private val accent: Int, private val accent2: Int, orbStyle: String = "none") : LinearLayout(ctx) {
    interface Listener {
        fun onPlus()
        fun onMic()
        fun onClose()
        fun onOpenChat()
    }

    enum class Phase { IDLE, LISTENING, THINKING, SPEAKING }

    var listener: Listener? = null

    private val d = resources.displayMetrics.density
    private fun dp(v: Int) = (v * d).toInt()

    private val panel = 0xF0121A2C.toInt()
    private val border = 0x33FFFFFF
    private val white = 0xFFEAF1FF.toInt()
    private val muted = 0xFF9AA6C2.toInt()

    private val title = text(13f, accent, bold = true)
    private val body = text(15.5f, white).apply { setLineSpacing(0f, 1.15f) }
    private val bodyScroll = ScrollView(ctx).apply { isVerticalScrollBarEnabled = false; addView(body) }
    private val card = LinearLayout(ctx).apply {
        orientation = VERTICAL
        background = rounded(panel, 24, border)
        setPadding(dp(18), dp(14), dp(18), dp(16))
        visibility = GONE
    }
    private val wave = com.jarvis.assistant.ui.kit.VoiceLineView(ctx, accent, accent2)
    /** v1.4.4: the orb floats above the bar with no background (Settings › Appearance › Quick-assist bar orb). */
    private val orb: com.jarvis.assistant.ui.kit.Orb? = if (orbStyle == "none") null
        else com.jarvis.assistant.ui.kit.Orbs.create(ctx, orbStyle, accent, accent2, 0xFFFF5C7A.toInt(), darkPage = true)
    private val orbBox = FrameLayout(ctx).apply { clipChildren = false; clipToPadding = false; z = 2f }
    private val head = LinearLayout(ctx)
    private val docked: Boolean get() = card.visibility == VISIBLE
    private val chipView = LinearLayout(ctx)
    private val chipText = text(13.5f, white)
    private val micIcon = ImageView(ctx)
    private val mic = FrameLayout(ctx)

    init {
        orientation = VERTICAL
        gravity = Gravity.CENTER_HORIZONTAL
        clipToPadding = false
        setPadding(dp(12), dp(8), dp(12), dp(12))

        // card
        head.apply { orientation = HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
        if (orb == null) head.addView(FrameLayout(ctx).apply {
            background = GradientDrawable(GradientDrawable.Orientation.TL_BR, intArrayOf(accent, accent2)).apply { cornerRadius = dp(10).toFloat() }
            addView(icon("zap", 12, 0xFF03131C.toInt()), FrameLayout.LayoutParams(dp(12), dp(12), Gravity.CENTER))
        }, LayoutParams(dp(20), dp(20)).apply { rightMargin = dp(8) })
        head.addView(title, LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f))
        card.addView(head)
        card.addView(bodyScroll, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT).apply { topMargin = dp(8) })
        orb?.let { o ->
            o.view.isClickable = false
            orbBox.addView(o.view, FrameLayout.LayoutParams(dp(BIG), dp(BIG), Gravity.CENTER_HORIZONTAL))
            addView(orbBox, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT))
        }
        addView(card, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT).apply { bottomMargin = dp(10) })

        // chip
        val chip = chipView.apply {
            orientation = HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
            background = ripple(rounded(panel, 20, border), 20)
            setPadding(dp(14), dp(8), dp(16), dp(8))
            isClickable = true; isFocusable = true
            contentDescription = ctx.getString(R.string.live_open_chat)
            addView(icon("message-circle", 16, white), LayoutParams(dp(16), dp(16)).apply { rightMargin = dp(8) })
            addView(chipText.apply { text = ctx.getString(R.string.live_open_chat) })
            setOnClickListener { listener?.onOpenChat() }
        }
        addView(chip, LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT).apply { bottomMargin = dp(10) })

        // pill
        val pill = LinearLayout(ctx).apply {
            orientation = HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
            background = rounded(panel, 34, border)
            elevation = dp(8).toFloat()
            setPadding(dp(8), dp(8), dp(8), dp(8))
            isClickable = true // receives the whole gesture, so a swipe down on the waveform closes the bar
        }
        pill.addView(roundButton("plus", R.string.live_plus, 0x1FFFFFFF) { listener?.onPlus() }, LayoutParams(dp(52), dp(52)))
        pill.addView(wave, LayoutParams(0, dp(40), 1f).apply { leftMargin = dp(12); rightMargin = dp(12) })
        mic.apply {
            background = ripple(GradientDrawable(GradientDrawable.Orientation.TL_BR, intArrayOf(accent, accent2)).apply { cornerRadius = dp(26).toFloat() }, 26)
            isClickable = true; isFocusable = true
            micIcon.setImageResource(Icons.res(ctx, "mic")); micIcon.imageTintList = ColorStateList.valueOf(0xFF03131C.toInt())
            addView(micIcon, FrameLayout.LayoutParams(dp(24), dp(24), Gravity.CENTER))
            setOnClickListener { listener?.onMic() }
        }
        pill.addView(mic, LayoutParams(dp(52), dp(52)))
        pill.addView(roundButton("x", R.string.live_close, 0x33FF6B7D) { listener?.onClose() }, LayoutParams(dp(52), dp(52)).apply { leftMargin = dp(8) })
        addSwipeToClose(pill)
        addView(pill, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT))
        setPhase(Phase.IDLE, null)
        placeOrb(animate = false)
    }

    /** Big and centred above the bar, or small and docked on the answer card's top-left corner (overlapping it) - animated between the two. */
    private fun placeOrb(animate: Boolean = true) {
        val o = orb ?: return
        val lp = o.view.layoutParams as FrameLayout.LayoutParams
        val want = if (docked) dp(SMALL) else dp(BIG)
        val grav = if (docked) Gravity.START else Gravity.CENTER_HORIZONTAL
        val obLp = orbBox.layoutParams as LayoutParams
        val overlap = if (docked) -dp(SMALL / 2 + 4) else dp(2)
        if (lp.width == want && lp.gravity == grav && obLp.bottomMargin == overlap && animate) return
        if (animate && isAttachedToWindow) android.transition.TransitionManager.beginDelayedTransition(this,
            android.transition.ChangeBounds().setDuration(280).setInterpolator(android.view.animation.DecelerateInterpolator(1.6f)))
        lp.width = want; lp.height = want; lp.gravity = grav; lp.leftMargin = if (docked) dp(2) else 0
        o.view.layoutParams = lp
        obLp.bottomMargin = overlap
        orbBox.layoutParams = obLp
        // the title moves right so it sits beside the docked orb instead of under it
        head.setPadding(if (docked) dp(SMALL - 10) else 0, 0, 0, 0)
        card.setPadding(dp(18), if (docked) dp(SMALL / 2 + 2) else dp(14), dp(18), dp(16))
    }

    // ------------------------------------------------------------------------------------------------ state
    fun setPhase(phase: Phase, status: String?) {
        val st = when (phase) {
            Phase.LISTENING -> com.jarvis.core.engine.EngineState.LISTENING; Phase.THINKING -> com.jarvis.core.engine.EngineState.THINKING
            Phase.SPEAKING -> com.jarvis.core.engine.EngineState.SPEAKING; Phase.IDLE -> com.jarvis.core.engine.EngineState.IDLE
        }
        wave.mode = st
        orb?.mode = st
        val listening = phase == Phase.LISTENING
        micIcon.setImageResource(Icons.res(context, if (listening) "square" else "mic"))
        mic.contentDescription = context.getString(if (listening) R.string.live_mic_stop else R.string.live_mic)
        title.text = buildString {
            append("JARVIS")
            val s = status ?: when (phase) {
                Phase.LISTENING -> context.getString(R.string.live_listening)
                Phase.THINKING -> context.getString(R.string.live_thinking)
                Phase.SPEAKING -> context.getString(R.string.live_speaking)
                Phase.IDLE -> context.getString(R.string.live_idle)
            }
            append("  ·  "); append(s)
        }
        if (phase == Phase.IDLE && body.text.isNullOrBlank()) card.visibility = GONE
        placeOrb()
    }

    fun setLevel(level: Float) { wave.level = level; orb?.level = level }

    /** Shows [text] in the card ([user] text is drawn dimmer, like a live transcript). Blank hides the card. */
    fun setText(text: String?, user: Boolean = false) {
        if (text.isNullOrBlank()) { body.text = ""; card.visibility = GONE; placeOrb(); return }
        body.text = text
        body.setTextColor(if (user) muted else white)
        body.maxLines = 8
        card.visibility = VISIBLE
        placeOrb()
        bodyScroll.post { bodyScroll.fullScroll(View.FOCUS_DOWN) }
    }

    /** The last few turns: what you said (dimmer) and what JARVIS answered. */
    fun setHistory(turns: List<Pair<Boolean, String>>) {
        if (turns.isEmpty()) { setText(null); return }
        val sb = android.text.SpannableStringBuilder()
        turns.takeLast(4).forEachIndexed { i, (user, t) ->
            if (i > 0) sb.append("\n")
            val start = sb.length
            sb.append(t.trim())
            sb.setSpan(android.text.style.ForegroundColorSpan(if (user) muted else white), start, sb.length, android.text.Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
        }
        body.text = sb
        body.maxLines = 10
        card.visibility = VISIBLE
        placeOrb()
        bodyScroll.post { bodyScroll.fullScroll(View.FOCUS_DOWN) }
    }

    /** Hides the "Open chat" chip (the assistant pill has its own way to the full chat). */
    fun setChipLabel(label: String?) {
        chipView.visibility = if (label == null) GONE else VISIBLE
        label?.let { chipText.text = it }
    }

    private companion object { const val BIG = 104; const val SMALL = 56 }

    // ------------------------------------------------------------------------------------------------ helpers
    private fun addSwipeToClose(v: View) {
        var downY = 0f; var downX = 0f
        v.setOnTouchListener { _, e ->
            when (e.actionMasked) {
                MotionEvent.ACTION_DOWN -> { downY = e.rawY; downX = e.rawX }
                MotionEvent.ACTION_UP -> {
                    val dy = e.rawY - downY; val dx = e.rawX - downX
                    if (dy > dp(48) && dy > abs(dx) * 1.5f) { listener?.onClose(); return@setOnTouchListener true }
                }
            }
            false
        }
    }

    private fun text(size: Float, color: Int, bold: Boolean = false) = TextView(context).apply {
        setTextColor(color); setTextSize(TypedValue.COMPLEX_UNIT_SP, size)
        if (bold) typeface = Typeface.DEFAULT_BOLD
        includeFontPadding = false
        ellipsize = TextUtils.TruncateAt.END
    }

    private fun icon(name: String, size: Int, tint: Int) = ImageView(context).apply {
        setImageResource(Icons.res(context, name)); imageTintList = ColorStateList.valueOf(tint)
        importantForAccessibility = IMPORTANT_FOR_ACCESSIBILITY_NO
        layoutParams = LayoutParams(dp(size), dp(size))
    }

    private fun roundButton(name: String, label: Int, fill: Int, onClick: () -> Unit) = FrameLayout(context).apply {
        background = ripple(GradientDrawable().apply { shape = GradientDrawable.OVAL; setColor(fill) }, 26)
        isClickable = true; isFocusable = true
        contentDescription = context.getString(label)
        addView(icon(name, 22, white), FrameLayout.LayoutParams(dp(22), dp(22), Gravity.CENTER))
        setOnClickListener { onClick() }
    }

    private fun rounded(color: Int, radius: Int, stroke: Int) = GradientDrawable().apply {
        setColor(color); cornerRadius = dp(radius).toFloat(); setStroke(dp(1), stroke)
    }

    private fun ripple(base: android.graphics.drawable.Drawable, radius: Int) =
        RippleDrawable(ColorStateList.valueOf(0x40FFFFFF), base, GradientDrawable().apply { setColor(Color.WHITE); cornerRadius = dp(radius).toFloat() })
}
