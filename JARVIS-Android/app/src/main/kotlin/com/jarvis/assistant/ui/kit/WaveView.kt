package com.jarvis.assistant.ui.kit

import android.content.Context
import android.graphics.Canvas
import android.graphics.LinearGradient
import android.graphics.Paint
import android.graphics.Shader
import android.provider.Settings as AndroidSettings
import android.view.View
import kotlin.math.max
import kotlin.math.min
import kotlin.math.sin

/**
 * Rounded bars that move with the voice: the waveform of the Live bar, the chat composer and the island card.
 *
 * - [active] false: flat, dim bars (nothing is drawn per frame).
 * - [active] true: bars follow [level] (0..1, smoothed) with a gentle travelling wobble, so silence still looks alive.
 * Frames are only requested while attached, active and Android's animator scale is not 0 (the user turned animations off).
 */
class WaveView(context: Context, private val bars: Int = 5) : View(context) {
    var active: Boolean = false
        set(v) { if (field != v) { field = v; invalidate() } }
    var level: Float = 0f
        set(v) { target = v.coerceIn(0f, 1f) }

    private var colorA = 0xFF22D3EE.toInt()
    private var colorB = 0xFF4C9BFF.toInt()
    private var idle = 0x55FFFFFF
    private var target = 0f
    private var smooth = 0f
    private val start = System.nanoTime()
    private val paint = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.FILL }
    private val rect = android.graphics.RectF()
    private val animate: Boolean by lazy {
        try { AndroidSettings.Global.getFloat(context.contentResolver, AndroidSettings.Global.ANIMATOR_DURATION_SCALE, 1f) > 0f } catch (_: Exception) { true }
    }

    init { importantForAccessibility = IMPORTANT_FOR_ACCESSIBILITY_NO }

    fun setColors(a: Int, b: Int, idleColor: Int) { colorA = a; colorB = b; idle = idleColor; paint.shader = null; invalidate() }

    override fun onSizeChanged(w: Int, h: Int, oldw: Int, oldh: Int) { paint.shader = null }

    override fun onDraw(canvas: Canvas) {
        val w = width.toFloat(); val h = height.toFloat()
        if (w <= 0f || h <= 0f) return
        smooth += (target - smooth) * 0.25f
        val t = ((System.nanoTime() - start) / 1e9).toFloat()
        val gap = w / (bars * 2f - 1f)
        val barW = gap
        if (active) {
            if (paint.shader == null) paint.shader = LinearGradient(0f, 0f, w, 0f, colorA, colorB, Shader.TileMode.CLAMP)
        } else { paint.shader = null; paint.color = idle }
        for (i in 0 until bars) {
            val centre = 1f - kotlin.math.abs(i - (bars - 1) / 2f) / ((bars + 1) / 2f)   // middle bars taller
            val wob = 0.5f + 0.5f * sin(t * 6.5f + i * 1.15f)
            val k = if (active) min(1f, 0.22f + centre * 0.25f + smooth * (0.55f + 0.45f * wob) + 0.12f * wob) else 0.22f
            val bh = max(barW, h * k)
            val x = i * gap * 2f
            rect.set(x, (h - bh) / 2f, x + barW, (h + bh) / 2f)
            canvas.drawRoundRect(rect, barW / 2f, barW / 2f, paint)
        }
        if (active && animate && isAttachedToWindow) postInvalidateOnAnimation()
    }
}
