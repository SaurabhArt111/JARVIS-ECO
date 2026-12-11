package com.jarvis.assistant.ui.kit

import android.annotation.SuppressLint
import android.content.Context
import android.view.MotionEvent
import android.view.VelocityTracker
import android.view.View
import android.view.ViewConfiguration
import android.widget.ScrollView
import kotlin.math.abs

/**
 * v1.4.3: the scrolling body of a bottom sheet. Never taller than [maxPx] (so long sheets scroll instead of running off the screen), and a
 * downward drag that starts while it is scrolled to the top moves the whole sheet ([sheet]) down; let go far / fast enough and it closes.
 */
@SuppressLint("ViewConstructor")
class SheetScroll(ctx: Context, private val maxPx: Int, private val sheet: () -> View?, private val onDismiss: () -> Unit) : ScrollView(ctx) {
    private val slop = ViewConfiguration.get(ctx).scaledTouchSlop
    private val dismissAt = 110 * ctx.resources.displayMetrics.density
    private var downY = 0f
    private var dragging = false
    private var vt: VelocityTracker? = null

    override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
        super.onMeasure(widthMeasureSpec, MeasureSpec.makeMeasureSpec(maxPx, MeasureSpec.AT_MOST))
    }

    override fun onInterceptTouchEvent(e: MotionEvent): Boolean {
        when (e.actionMasked) {
            MotionEvent.ACTION_DOWN -> { downY = e.rawY; dragging = false }
            MotionEvent.ACTION_MOVE -> if (!dragging && scrollY == 0 && e.rawY - downY > slop * 1.5f && abs(e.rawY - downY) > slop) { dragging = true; return true }
        }
        return super.onInterceptTouchEvent(e)
    }

    @SuppressLint("ClickableViewAccessibility")
    override fun onTouchEvent(e: MotionEvent): Boolean {
        if (!dragging) {
            if (e.actionMasked == MotionEvent.ACTION_MOVE && scrollY == 0 && e.rawY - downY > slop * 1.5f) dragging = true
            else return super.onTouchEvent(e)
        }
        return drag(e)
    }

    /** Also used by the sheet's handle / header area. */
    fun drag(e: MotionEvent): Boolean {
        val s = sheet() ?: return false
        if (vt == null) vt = VelocityTracker.obtain()
        vt?.addMovement(e)
        when (e.actionMasked) {
            MotionEvent.ACTION_DOWN -> downY = e.rawY
            MotionEvent.ACTION_MOVE -> s.translationY = (e.rawY - downY).coerceAtLeast(0f)
            MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> {
                vt?.computeCurrentVelocity(1000); val v = vt?.yVelocity ?: 0f
                vt?.recycle(); vt = null; dragging = false
                if (s.translationY > dismissAt || v > 1800) s.animate().translationY(s.height.toFloat()).setDuration(160).withEndAction { onDismiss() }.start()
                else s.animate().translationY(0f).setDuration(160).start()
            }
        }
        return true
    }
}
