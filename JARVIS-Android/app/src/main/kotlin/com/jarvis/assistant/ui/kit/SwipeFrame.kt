package com.jarvis.assistant.ui.kit

import android.content.Context
import android.graphics.Rect
import android.view.GestureDetector
import android.view.MotionEvent
import android.view.View
import android.view.ViewGroup
import android.widget.AbsSeekBar
import android.widget.FrameLayout
import android.widget.HorizontalScrollView
import kotlin.math.abs

/**
 * v1.4.1: wraps a page so a horizontal swipe moves to the next / previous section (the tabs of PC link, …). It only watches the touches -
 * buttons, rows and vertical scrolling work as before. A swipe that starts on something that scrolls sideways itself (the tab strip,
 * a slider) is left to that view.
 */
class SwipeFrame(ctx: Context, private val onSwipe: (next: Boolean) -> Boolean) : FrameLayout(ctx) {
    private var blocked = false
    private val minDist = 72 * ctx.resources.displayMetrics.density

    private val detector = GestureDetector(ctx, object : GestureDetector.SimpleOnGestureListener() {
        override fun onDown(e: MotionEvent): Boolean = true
        override fun onFling(e1: MotionEvent?, e2: MotionEvent, vx: Float, vy: Float): Boolean {
            if (blocked || e1 == null) return false
            val dx = e2.x - e1.x
            val dy = e2.y - e1.y
            if (abs(dx) < minDist || abs(dx) < abs(dy) * 2.2f || abs(vx) < 600) return false
            return onSwipe(dx < 0)
        }
    })

    override fun dispatchTouchEvent(ev: MotionEvent): Boolean {
        if (ev.actionMasked == MotionEvent.ACTION_DOWN) blocked = sidewaysScrollerAt(this, ev.rawX.toInt(), ev.rawY.toInt())
        try { detector.onTouchEvent(ev) } catch (_: Exception) { }
        return super.dispatchTouchEvent(ev)
    }

    private fun sidewaysScrollerAt(v: View, x: Int, y: Int): Boolean {
        if (v.visibility != View.VISIBLE) return false
        val r = Rect()
        if (!v.getGlobalVisibleRect(r) || !r.contains(x, y)) return false
        if (v is HorizontalScrollView || v is AbsSeekBar || v.tag == "noswipe") return true
        if (v is ViewGroup) for (i in 0 until v.childCount) if (sidewaysScrollerAt(v.getChildAt(i), x, y)) return true
        return false
    }
}
