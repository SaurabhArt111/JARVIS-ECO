package com.jarvis.core.island

import kotlin.math.abs
import kotlin.math.max
import kotlin.math.min
import kotlin.math.roundToInt

/** A rectangle in pixels; right/bottom are exclusive edges (width = right - left). */
data class RectPx(val left: Int, val top: Int, val right: Int, val bottom: Int) {
    val width: Int get() = right - left
    val height: Int get() = bottom - top
    val centerX: Float get() = (left + right) / 2f
    val centerY: Float get() = (top + bottom) / 2f
    val isEmpty: Boolean get() = width <= 0 || height <= 0

    fun intersects(o: RectPx): Boolean = left < o.right && o.left < right && top < o.bottom && o.top < bottom
    fun inflate(d: Int) = RectPx(left - d, top - d, right + d, bottom + d)
}

data class InsetsPx(val left: Int = 0, val top: Int = 0, val right: Int = 0, val bottom: Int = 0)

data class SizeDp(val width: Float, val height: Float)

enum class IslandPosition {
    AUTO, LEFT, CENTER, RIGHT;

    companion object {
        fun fromSetting(v: String?): IslandPosition = values().firstOrNull { it.name.equals(v?.trim(), ignoreCase = true) } ?: AUTO
    }
}

enum class IslandAnchor { LEFT, CENTER, RIGHT }

/**
 * How the resting island looks (v1.1, setting IslandStyle):
 *  - RING  short glowing arcs on both sides of the punch-hole camera, nothing above or below it ("JARVIS is on"); it becomes the full island
 *          as soon as something happens. Needs a camera cutout; without one it behaves like PILL.
 *  - NOTCH a black notch hanging from the top edge (rounded bottom corners only), widened around the camera.
 *  - PILL  the floating black pill (the original look).
 */
enum class IslandShape {
    RING, NOTCH, PILL;
    companion object {
        fun fromSetting(v: String?): IslandShape = values().firstOrNull { it.name.equals(v?.trim(), ignoreCase = true) } ?: RING
    }
}

/** Where the placement came from: the display cutout, the user's explicit choice, or the built-in top-centre default. */
enum class IslandSource { CUTOUT, SETTING, FALLBACK }

/** The user's choices from Settings (position, offsets in dp, size in percent). */
data class IslandConfig(val position: IslandPosition = IslandPosition.AUTO, val offsetXdp: Float = 0f, val offsetYdp: Float = 0f, val sizePercent: Int = 100,
                        /** Keep the island where it physically is (at the camera / where the user put it) when the screen rotates. */
                        val followDevice: Boolean = true, val shape: IslandShape = IslandShape.PILL,
                        /** v1.3 ring calibration: gap between the lens and the arcs (dp), and a fine shift (dp) when a phone reports its camera off-centre. */
                        val ringGapDp: Float = 3f, val ringNudgeXdp: Float = 0f, val ringNudgeYdp: Float = 0f)

data class IslandInputs(
    /** Size of the window the island lives in (current window bounds, so folding and split-screen are handled). */
    val displayWidth: Int,
    val displayHeight: Int,
    val density: Float,
    /** Surface.ROTATION_*; only used in the explanation, the cutout rectangles are already in the rotated coordinate space. */
    val rotation: Int = 0,
    val statusBarHeight: Int = 0,
    /** DisplayCutout safe insets (and waterfall insets). */
    val safeInsets: InsetsPx = InsetsPx(),
    /** DisplayCutout.getBoundingRects(), in the same coordinates as the window. May be empty or contain nonsense; both are handled. */
    val cutouts: List<RectPx> = emptyList(),
    val config: IslandConfig = IslandConfig(),
    val expanded: Boolean = false,
    val compact: SizeDp = SizeDp(168f, 36f),
    val expandedSize: SizeDp = SizeDp(340f, 168f),
    /** v1.3: bounds of the cutout PATH (DisplayCutout.getCutoutPath, API 31+) - the real punch-hole outline, often much tighter than the bounding rect. */
    val lenses: List<RectPx> = emptyList(),
)

/**
 * Result of [IslandGeometry.place]. [x]/[y]/[width]/[height] describe the island itself; [hit] is the (larger) touch window, at least 48 dp each way;
 * [keepOut] are cutout rectangles (display coordinates) that lie inside the island's bounds: the view must draw nothing and offer nothing to touch there.
 */
data class IslandPlacement(
    val x: Int, val y: Int, val width: Int, val height: Int,
    val anchor: IslandAnchor,
    val source: IslandSource,
    val reason: String,
    val hit: RectPx,
    val keepOut: List<RectPx> = emptyList(),
) {
    val bounds: RectPx get() = RectPx(x, y, x + width, y + height)
}

/**
 * Pure placement maths for the overlay island. It only ever sees what Android reports about the display cutout (DisplayCutout bounding rectangles and
 * insets); it does NOT know where the physical camera is and never claims to. With no usable cutout information the island goes to a configurable top-centre.
 *
 * Rules (each covered by tests):
 *  - a cutout in the top/status-bar band decides the anchor: centred -> the island wraps around it (content is kept off the cutout via [IslandPlacement.keepOut]);
 *    left or right -> the island sits beside it, toward the middle of the screen;
 *  - several cutouts: the one nearest the top edge wins, the wider one on a tie; cutouts on the side edges (landscape) only push the island away from them;
 *  - the user's position/offset choices override the automatic ones, but never move the island off screen or into a cutout it could avoid;
 *  - without a usable cutout the island is top-centre below the status bar; it is always inside the safe insets and at least 48 dp touchable.
 */
object IslandGeometry {
    private const val CENTER_BAND = 0.12f      // cutout centre within 12 % of the middle of the screen counts as "centred"
    private const val MIN_TOUCH_DP = 48f

    /**
     * The camera lens inside a cutout: the cutout-path bounds when Android gives them (and they sit inside the cutout), otherwise a circle estimated
     * from the bounding rect - its diameter is the SHORT side, and a rect that is much taller than wide hangs from the top edge, so the lens sits at
     * its bottom. A wide rect is a notch (not a hole): then the whole rect is used.
     */
    fun lensOf(cutout: RectPx, lenses: List<RectPx> = emptyList()): RectPx {
        lenses.firstOrNull { it.width > 0 && it.height > 0 && it.centerX >= cutout.left && it.centerX <= cutout.right && it.centerY >= cutout.top && it.centerY <= cutout.bottom }
            ?.let { l -> val d = min(l.width, l.height); return RectPx((l.centerX - d / 2f).roundToInt(), (l.centerY - d / 2f).roundToInt(), (l.centerX - d / 2f).roundToInt() + d, (l.centerY - d / 2f).roundToInt() + d) }
        val w = cutout.width; val h = cutout.height
        if (w > h * 2) return cutout                                          // a notch
        val d = min(w, h)
        val cx = cutout.centerX
        val cy = if (h > w * 1.2f) cutout.bottom - d / 2f else cutout.centerY
        val l = (cx - d / 2f).roundToInt(); val t = (cy - d / 2f).roundToInt()
        return RectPx(l, t, l + d, t + d)
    }

    fun place(i: IslandInputs): IslandPlacement =
        if (i.config.followDevice && i.rotation in 1..3 && i.displayWidth > 0 && i.displayHeight > 0) placeFollowingDevice(i) else placeUpright(i)

    /**
     * Rotated screen: work out the placement in the phone's natural (portrait) orientation - where the camera and the user's chosen spot really are - and turn
     * it with the screen, so the island stays at the same physical place: in landscape it is a vertical pill on the camera's edge. When it opens, the card
     * appears upright beside it (readable), and shrinks back into the pill.
     */
    private fun placeFollowingDevice(i: IslandInputs): IslandPlacement {
        val r = i.rotation
        val w = i.displayWidth; val h = i.displayHeight
        val w0 = if (r == 2) w else h                   // natural width / height
        val h0 = if (r == 2) h else w
        val toNat: (RectPx) -> RectPx = { c ->
            when (r) {
                1 -> RectPx(w0 - c.bottom, c.left, w0 - c.top, c.right)
                3 -> RectPx(c.top, h0 - c.right, c.bottom, h0 - c.left)
                else -> RectPx(w0 - c.right, h0 - c.bottom, w0 - c.left, h0 - c.top)
            }
        }
        val fromNat: (RectPx) -> RectPx = { n ->
            when (r) {
                1 -> RectPx(n.top, w0 - n.right, n.bottom, w0 - n.left)
                3 -> RectPx(h0 - n.bottom, n.left, h0 - n.top, n.right)
                else -> RectPx(w0 - n.right, h0 - n.bottom, w0 - n.left, h0 - n.top)
            }
        }
        val si = i.safeInsets
        val natIns = when (r) {
            1 -> InsetsPx(left = si.bottom, top = si.left, right = si.top, bottom = si.right)
            3 -> InsetsPx(left = si.top, top = si.right, right = si.bottom, bottom = si.left)
            else -> InsetsPx(left = si.right, top = si.bottom, right = si.left, bottom = si.top)
        }
        val nat = placeUpright(i.copy(displayWidth = w0, displayHeight = h0, rotation = 0, statusBarHeight = natIns.top, safeInsets = natIns,
            cutouts = i.cutouts.map(toNat), expanded = false))
        val d = if (i.density.isFinite() && i.density > 0f) i.density else 1f
        fun dp(v: Float) = (v * d).roundToInt()
        val pill = fromNat(nat.bounds)
        val keep = nat.keepOut.map(fromNat)
        val anchor = when (r) { 1 -> IslandAnchor.LEFT; 3 -> IslandAnchor.RIGHT; else -> IslandAnchor.CENTER }
        val why = nat.reason + "; kept at the same physical place after rotating the screen"
        if (!i.expanded) return IslandPlacement(pill.left, pill.top, pill.width, pill.height, anchor, nat.source, why, hitRect(pill, dp(MIN_TOUCH_DP), w, h), keep)

        val margin = dp(8f); val gap = dp(6f)
        val scale = i.config.sizePercent.coerceIn(60, 160) / 100f
        val minX = si.left + margin; val maxR = w - si.right - margin
        val minY = si.top + margin; val maxB = h - si.bottom - margin
        val ew = min(dp(i.expandedSize.width * scale), max(maxR - minX, 1))
        val eh = min(dp(i.expandedSize.height * scale), max(maxB - minY, 1))
        val (ex, ey) = when (r) {
            1 -> (pill.right + gap) to (pill.centerY - eh / 2f).roundToInt()
            3 -> (pill.left - gap - ew) to (pill.centerY - eh / 2f).roundToInt()
            else -> (pill.centerX - ew / 2f).roundToInt() to (pill.top - gap - eh)
        }
        val x = clampRange(ex, minX, maxR - ew); val y = clampRange(ey, minY, maxB - eh)
        val card = RectPx(x, y, x + ew, y + eh)
        val clipped = i.cutouts.mapNotNull { clip(it, w, h) }
        return IslandPlacement(x, y, ew, eh, anchor, nat.source, "$why; opened beside it", hitRect(card, dp(MIN_TOUCH_DP), w, h), keepOutFor(card, clipped, gap))
    }

    /** A drag on the rotated screen, turned into the natural orientation (where offsets are stored). */
    fun toNaturalDelta(rotation: Int, dx: Int, dy: Int): Pair<Int, Int> = when (rotation) {
        1 -> -dy to dx
        2 -> -dx to -dy
        3 -> dy to -dx
        else -> dx to dy
    }

    private fun placeUpright(i: IslandInputs): IslandPlacement {
        val d = if (i.density.isFinite() && i.density > 0f) i.density else 1f
        fun dp(v: Float) = (v * d).roundToInt()
        val w = i.displayWidth
        val h = i.displayHeight
        val scale = i.config.sizePercent.coerceIn(60, 160) / 100f
        val compactW = dp(i.compact.width * scale)
        val compactH = max(dp(i.compact.height * scale), dp(28f))

        if (w <= 0 || h <= 0) {
            val r = RectPx(0, 0, max(compactW, 0), max(compactH, 0))
            return IslandPlacement(0, 0, r.width, r.height, IslandAnchor.CENTER, IslandSource.FALLBACK, "display size unknown", r)
        }

        val margin = dp(8f)
        val gap = dp(8f)
        val ins = InsetsPx(i.safeInsets.left.coerceIn(0, w / 3), i.safeInsets.top.coerceIn(0, h / 3), i.safeInsets.right.coerceIn(0, w / 3), i.safeInsets.bottom.coerceIn(0, h / 3))
        val minX = ins.left + margin
        val maxRight = w - ins.right - margin
        val bar = (if (i.statusBarHeight > 0) i.statusBarHeight else dp(24f)).coerceIn(0, h / 4)
        val landscape = w > h

        // ---- usable cutouts: clipped to the window, non-empty, not absurdly large
        val valid = i.cutouts.mapNotNull { clip(it, w, h) }.filter { it.width <= w * 9 / 10 && it.height <= h * 9 / 10 }
        val band = max(bar, dp(32f))
        val topCandidates = valid.filter { it.top <= band && it.height <= h / 4 && it.width <= w * 6 / 10 }
            .sortedWith(compareBy<RectPx> { it.top }.thenByDescending { it.width })
        val primary = topCandidates.firstOrNull()

        val cfg = i.config
        val minY = if (primary != null) 0 else bar
        var anchor: IslandAnchor
        var source: IslandSource
        var reason: String
        var cw = compactW
        val ch = compactH
        var x: Int
        var y: Int

        fun rowY(p: RectPx) = max(dp(2f), (p.centerY - ch / 2f).roundToInt())

        if (cfg.position == IslandPosition.AUTO) {
            if (primary != null) {
                val cx = primary.centerX
                anchor = when {
                    abs(cx - w / 2f) <= w * CENTER_BAND -> IslandAnchor.CENTER
                    cx < w / 2f -> IslandAnchor.LEFT
                    else -> IslandAnchor.RIGHT
                }
                source = IslandSource.CUTOUT
                y = rowY(primary)
                when (anchor) {
                    IslandAnchor.CENTER -> {
                        cw = max(cw, primary.width + 2 * dp(32f))
                        x = (cx - cw / 2f).roundToInt()
                        reason = "wraps the ${if (primary.width > dp(120f)) "wide notch" else "cutout"} at the top centre"
                    }
                    IslandAnchor.LEFT -> {
                        x = primary.right + gap
                        reason = "beside the cutout on the left, toward the middle"
                    }
                    IslandAnchor.RIGHT -> {
                        cw = min(cw, max(primary.left - gap - minX, 0)).let { if (it < dp(96f)) cw else it }
                        x = primary.left - gap - cw
                        reason = "beside the cutout on the right, toward the middle"
                    }
                }
                // beside-the-cutout needs room; otherwise drop under it
                if (anchor == IslandAnchor.LEFT) {
                    val room = maxRight - x
                    if (room < dp(96f)) { anchor = IslandAnchor.CENTER; x = (w - cw) / 2; y = primary.bottom + dp(4f); reason = "no room beside the cutout; placed below it" }
                    else cw = min(cw, room)
                } else if (anchor == IslandAnchor.RIGHT && x < minX) {
                    anchor = IslandAnchor.CENTER; x = (w - cw) / 2; y = primary.bottom + dp(4f); reason = "no room beside the cutout; placed below it"
                }
            } else {
                anchor = IslandAnchor.CENTER
                source = IslandSource.FALLBACK
                x = (w - cw) / 2
                y = bar + dp(4f)
                reason = when {
                    valid.isEmpty() -> "no display cutout reported; top-centre default"
                    landscape -> "the cutout is on a side edge in landscape; island kept at the top centre"
                    else -> "no cutout in the top band; top-centre default"
                }
            }
        } else {
            source = IslandSource.SETTING
            anchor = when (cfg.position) { IslandPosition.LEFT -> IslandAnchor.LEFT; IslandPosition.RIGHT -> IslandAnchor.RIGHT; else -> IslandAnchor.CENTER }
            y = if (primary != null) rowY(primary) else bar + dp(4f)
            x = when (anchor) { IslandAnchor.LEFT -> minX; IslandAnchor.RIGHT -> maxRight - cw; IslandAnchor.CENTER -> (w - cw) / 2 }
            reason = "position chosen in settings (${anchor.name.lowercase()})"
        }

        // ---- the user's offsets, then clamp into the safe area
        val dx = dp(cfg.offsetXdp).coerceIn(-w / 2, w / 2)
        val dy = dp(cfg.offsetYdp).coerceIn(-h / 4, h / 2)
        if (dx != 0 || dy != 0) reason += "; moved by your offset"
        x += dx
        y += dy
        cw = cw.coerceIn(1, max(maxRight - minX, 1))
        x = clampRange(x, minX, maxRight - cw)
        y = clampRange(y, minY, h - ins.bottom - margin - ch)

        // ---- keep clear of cutouts that can be avoided (everything except the wrap-around case)
        var rect = RectPx(x, y, x + cw, y + ch)
        val wrap = anchor == IslandAnchor.CENTER && primary != null && cfg.position != IslandPosition.LEFT && cfg.position != IslandPosition.RIGHT
        if (!wrap) {
            for (pass in 0 until 3) {
                val hitC = valid.firstOrNull { it.inflate(gap / 2).intersects(rect) } ?: break
                val roomRight = maxRight - (hitC.right + gap)
                val roomLeft = (hitC.left - gap) - minX
                val toRight = cfg.position != IslandPosition.RIGHT && (roomRight >= cw || roomRight >= roomLeft)
                val nx = if (toRight) hitC.right + gap else hitC.left - gap - cw
                if (nx >= minX && nx + cw <= maxRight) { x = nx; reason += "; shifted clear of the cutout" }
                else { y = clampRange(hitC.bottom + dp(4f), minY, h - ins.bottom - margin - ch); reason += "; moved below the cutout" }
                rect = RectPx(x, y, x + cw, y + ch)
            }
        }

        var compactPlacement = IslandPlacement(x, y, cw, ch, anchor, source, reason, hitRect(rect, dp(MIN_TOUCH_DP), w, h), keepOutFor(rect, valid, gap))
        // ---- v1.1 shapes. RING: a tight frame around the camera (the view draws only two side arcs). NOTCH: hangs from the top edge.
        if (cfg.position == IslandPosition.AUTO && cfg.shape == IslandShape.RING && primary != null && !landscape) {
            // v1.3: hug the LENS, not the cutout's bounding rectangle. Many phones (Xiaomi / Redmi / POCO among them) report a bounding rect that is
            // far bigger than the punch hole - often the full status-bar height - so the arcs floated a long way from the camera.
            val lens = lensOf(primary, i.lenses)
            val pad = dp(cfg.ringGapDp.coerceIn(0f, 16f)) + dp(3f)        // gap to the lens + arc thickness
            val rw = lens.width + 2 * pad
            val cxL = lens.centerX + dp(cfg.ringNudgeXdp.coerceIn(-40f, 40f))
            val cyL = lens.centerY + dp(cfg.ringNudgeYdp.coerceIn(-40f, 40f))
            val rx = (cxL - rw / 2f).roundToInt()
            val ry = max(0, (cyL - rw / 2f).roundToInt())
            val ring = RectPx(rx, ry, rx + rw, ry + rw)
            val ringPlacement = IslandPlacement(rx, ry, rw, rw, IslandAnchor.CENTER, IslandSource.CUTOUT, "a ring around the camera cutout",
                hitRect(ring, dp(MIN_TOUCH_DP), w, h), listOf(primary))
            if (!i.expanded) return ringPlacement
            compactPlacement = compactPlacement.copy(anchor = IslandAnchor.CENTER, x = (primary.centerX - cw / 2f).roundToInt().let { clampRange(it, minX, maxRight - cw) })
        } else if (cfg.shape == IslandShape.NOTCH && !landscape) {
            val nw = max(cw, (primary?.width ?: 0) + 2 * dp(44f)).coerceAtMost(max(maxRight - minX, 1))
            val nh = max(max(bar, (primary?.bottom ?: 0) + dp(6f)), dp(28f))
            val cx = if (primary != null && cfg.position == IslandPosition.AUTO) primary.centerX else x + cw / 2f
            val nx = clampRange((cx - nw / 2f).roundToInt(), minX, maxRight - nw)
            val notch = RectPx(nx, 0, nx + nw, nh)
            compactPlacement = IslandPlacement(nx, 0, nw, nh, IslandAnchor.CENTER, source, "a notch from the top edge", hitRect(notch, dp(MIN_TOUCH_DP), w, h), keepOutFor(notch, valid, gap))
        }
        if (!i.expanded) return compactPlacement
        return expand(compactPlacement, i, ::dp, valid, w, h, ins, margin, gap, scale)
    }

    private fun expand(c: IslandPlacement, i: IslandInputs, dp: (Float) -> Int, valid: List<RectPx>, w: Int, h: Int, ins: InsetsPx, margin: Int, gap: Int, scale: Float): IslandPlacement {
        val minX = ins.left + margin
        val maxRight = w - ins.right - margin
        val maxW = max(maxRight - minX, 1)
        val ew = dp(i.expandedSize.width * scale).coerceIn(min(dp(200f), maxW), maxW)
        val availH = max(h - ins.bottom - margin - c.y, dp(80f))
        val eh = min(dp(i.expandedSize.height * scale), availH).coerceAtLeast(c.height)
        val ex = when (c.anchor) {
            IslandAnchor.CENTER -> (c.x + c.width / 2f - ew / 2f).roundToInt()
            IslandAnchor.LEFT -> c.x
            IslandAnchor.RIGHT -> c.x + c.width - ew
        }.let { clampRange(it, minX, maxRight - ew) }
        val rect = RectPx(ex, c.y, ex + ew, c.y + eh)
        return c.copy(x = ex, width = ew, height = eh, hit = hitRect(rect, dp(MIN_TOUCH_DP), w, h), keepOut = keepOutFor(rect, valid, gap), reason = c.reason + "; expanded downward")
    }

    private fun keepOutFor(rect: RectPx, cutouts: List<RectPx>, gap: Int): List<RectPx> = cutouts.filter { it.inflate(gap / 2).intersects(rect) }

    private fun hitRect(r: RectPx, minDim: Int, w: Int, h: Int): RectPx {
        val needW = max(minDim - r.width, 0)
        val needH = max(minDim - r.height, 0)
        val left = clampRange(r.left - needW / 2, 0, max(w - max(r.width, minDim), 0))
        val top = clampRange(r.top - needH / 2, 0, max(h - max(r.height, minDim), 0))
        return RectPx(left, top, min(left + max(r.width, minDim), w), min(top + max(r.height, minDim), h))
    }

    private fun clip(r: RectPx, w: Int, h: Int): RectPx? {
        val c = RectPx(max(r.left, 0), max(r.top, 0), min(r.right, w), min(r.bottom, h))
        return if (c.isEmpty) null else c
    }

    /** Like coerceIn but tolerates hi < lo (tiny screens): the low bound wins, so the result is never negative-sized nonsense. */
    private fun clampRange(v: Int, lo: Int, hi: Int): Int = if (hi < lo) lo else v.coerceIn(lo, hi)
}
