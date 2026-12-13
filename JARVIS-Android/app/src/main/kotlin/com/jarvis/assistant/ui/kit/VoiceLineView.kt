package com.jarvis.assistant.ui.kit

import android.content.Context
import android.graphics.Canvas
import android.graphics.LinearGradient
import android.graphics.Paint
import android.graphics.Path
import android.graphics.Shader
import android.os.SystemClock
import android.view.View
import com.jarvis.core.engine.EngineState
import kotlin.math.PI
import kotlin.math.sin

/**
 * v1.4.4 - the voice line in the quick-assist bar: three soft waves of light that follow your voice (listening), JARVIS' voice (speaking),
 * drift slowly while thinking and settle into a calm thin line when idle. Tapered at both ends, accent → accent2 gradient, ~30 fps,
 * and nothing at all while off screen.
 */
class VoiceLineView(ctx: Context, private val accent: Int, private val accent2: Int) : View(ctx) {
    var mode: EngineState = EngineState.IDLE
        set(v) { field = v; invalidate() }
    var level: Float = 0f
        set(v) { field = v.coerceIn(0f, 1f) }

    private val d = resources.displayMetrics.density
    private val paints = List(3) { i -> Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE; strokeCap = Paint.Cap.ROUND; strokeJoin = Paint.Join.ROUND
        strokeWidth = d * floatArrayOf(2.6f, 1.8f, 1.3f)[i]
    } }
    private val path = Path()
    private var amp = 0f
    private var t = 0f
    private var lastNs = 0L
    private var shaderW = -1
    private var shown = false

    override fun onVisibilityAggregated(isVisible: Boolean) { super.onVisibilityAggregated(isVisible); shown = isVisible; if (isVisible) { lastNs = 0L; invalidate() } }

    override fun onDraw(c: Canvas) {
        val w = width.toFloat(); val h = height.toFloat()
        if (w <= 0f || h <= 0f) return
        if (shaderW != width) {
            shaderW = width
            val sh = LinearGradient(0f, 0f, w, 0f, intArrayOf(accent, accent2, accent), null, Shader.TileMode.CLAMP)
            paints.forEach { it.shader = sh }
        }
        val now = System.nanoTime()
        val dt = if (lastNs == 0L) 0f else ((now - lastNs) / 1e9f).coerceIn(0f, 0.06f)
        lastNs = now
        val want = when (mode) {
            EngineState.LISTENING -> 0.12f + (level * 2.6f).coerceAtMost(1f) * 0.88f
            EngineState.SPEAKING -> 0.30f + 0.25f * (sin(SystemClock.uptimeMillis() / 140.0).toFloat() * 0.5f + 0.5f) + level * 0.3f
            EngineState.THINKING -> 0.14f
            else -> 0.025f
        }
        amp += (want.coerceAtMost(1f) - amp) * (dt * 9f).coerceAtMost(1f)
        t += dt * when (mode) { EngineState.THINKING -> 2.4f; EngineState.IDLE -> 0.6f; else -> 4f }
        val mid = h / 2f
        val step = 3f * d
        for (k in 0 until 3) {
            val freq = floatArrayOf(1.6f, 2.3f, 3.1f)[k]
            val ph = floatArrayOf(0f, 2.1f, 4.2f)[k]
            val a = amp * floatArrayOf(1f, 0.7f, 0.45f)[k] * (h / 2f - paints[k].strokeWidth)
            path.reset()
            var x = 0f
            while (x <= w) {
                val u = x / w
                val env = sin(PI * u).toFloat().let { it * it }
                val y = mid + a * env * sin((2.0 * PI * freq * u + ph + t * (1f + 0.25f * k)).toFloat())
                if (x == 0f) path.moveTo(x, y) else path.lineTo(x, y)
                x += step
            }
            paints[k].alpha = intArrayOf(255, 150, 95)[k]
            c.drawPath(path, paints[k])
        }
        // idle: a calm line needs few frames; Battery Saver halves them again (v1.4.6)
        val saver = try { context.getSystemService(android.os.PowerManager::class.java)?.isPowerSaveMode == true } catch (_: Exception) { false }
        if (shown) postInvalidateDelayed((if (mode == EngineState.IDLE) 80L else 33L) * (if (saver) 2 else 1))
    }

    init { importantForAccessibility = IMPORTANT_FOR_ACCESSIBILITY_NO }
}
