package com.jarvis.assistant.ui.map

import android.annotation.SuppressLint
import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.RectF
import android.os.Handler
import android.os.Looper
import android.util.LruCache
import android.view.GestureDetector
import android.view.MotionEvent
import android.view.ScaleGestureDetector
import android.view.View
import java.net.HttpURLConnection
import java.net.URL
import java.util.concurrent.Executors
import kotlin.math.PI
import kotlin.math.atan
import kotlin.math.cos
import kotlin.math.exp
import kotlin.math.floor
import kotlin.math.ln
import kotlin.math.max
import kotlin.math.min
import kotlin.math.pow
import kotlin.math.sinh
import kotlin.math.tan

/**
 * v1.4.5: satellite photos with roads and place names (Esri World Imagery + reference layers), or the OpenStreetMap street map.
 * v1.4.1: a small slippy map (OpenStreetMap raster tiles) for live location - no Google Play services or map SDK needed.
 * Drag to move, pinch or double-tap to zoom. Markers are drawn on top: a coloured dot with an initial and a name tag, plus an accuracy
 * circle. Tiles are fetched over HTTPS with a proper User-Agent (the OSM tile policy) and kept in memory; the attribution is always shown.
 * Only map pictures come from the tile server - positions never leave the app this way.
 */
class MapView(ctx: Context, private val dark: Boolean, private val accent: Int) : View(ctx) {
    /** [icon] (e.g. "smartphone", "monitor"): drawn as a white round badge with that icon, like a map pin - else a coloured dot with an initial and a name tag. */
    data class Marker(val id: String, val name: String, val lat: Double, val lon: Double, val accM: Double, val color: Int, val me: Boolean = false, val sub: String = "", val icon: String = "")

    /** v1.4.5: "satellite" (photo + roads + place names) or "map" (OpenStreetMap). */
    var style: String = "satellite"
        set(v) { field = v; invalidate() }
    private val layers: List<String> get() = if (style == "map") listOf("osm") else listOf("sat", "roads", "labels")
    private fun url(layer: String, z: Int, x: Int, y: Int) = when (layer) {
        "sat" -> "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/$z/$y/$x"
        "roads" -> "https://server.arcgisonline.com/ArcGIS/rest/services/Reference/World_Transportation/MapServer/tile/$z/$y/$x"
        "labels" -> "https://server.arcgisonline.com/ArcGIS/rest/services/Reference/World_Boundaries_and_Places/MapServer/tile/$z/$y/$x"
        else -> "https://tile.openstreetmap.org/$z/$x/$y.png"
    }
    private val icons = HashMap<String, android.graphics.drawable.Drawable?>()

    var markers: List<Marker> = emptyList()
        set(v) { field = v; invalidate() }
    var onMarkerTap: ((Marker) -> Unit)? = null

    private var zoom = 3.0                // fractional zoom
    private var cx = 0.5                  // centre in world units (0..1)
    private var cy = 0.5
    private var fitted = false
    private val density = ctx.resources.displayMetrics.density
    private val tiles = object : LruCache<String, Bitmap>(28 * 1024 * 1024) { override fun sizeOf(key: String, value: Bitmap) = value.byteCount }
    private val loading = HashSet<String>()
    private val failed = HashMap<String, Long>()
    private val main = Handler(Looper.getMainLooper())
    private val paint = Paint(Paint.ANTI_ALIAS_FLAG or Paint.FILTER_BITMAP_FLAG)
    private val text = Paint(Paint.ANTI_ALIAS_FLAG).apply { textSize = 12.5f * density; color = Color.WHITE; isFakeBoldText = true }

    companion object {
        private val pool = Executors.newFixedThreadPool(4)
        const val TILE = 256.0
        fun lonToX(lon: Double) = (lon + 180.0) / 360.0
        fun latToY(lat: Double): Double { val r = Math.toRadians(lat.coerceIn(-85.0, 85.0)); return (1 - ln(tan(r) + 1 / cos(r)) / PI) / 2 }
        fun xToLon(x: Double) = x * 360.0 - 180.0
        fun yToLat(y: Double) = Math.toDegrees(atan(sinh(PI * (1 - 2 * y))))
        fun distanceM(aLat: Double, aLon: Double, bLat: Double, bLon: Double): Double {
            val r = 6_371_000.0
            val dLat = Math.toRadians(bLat - aLat); val dLon = Math.toRadians(bLon - aLon)
            val h = Math.sin(dLat / 2).pow(2) + cos(Math.toRadians(aLat)) * cos(Math.toRadians(bLat)) * Math.sin(dLon / 2).pow(2)
            return 2 * r * Math.asin(Math.sqrt(h))
        }
    }

    private fun worldPx() = TILE * 2.0.pow(zoom) * density

    /** Centre on one point (zoom stays unless given). */
    fun centerOn(lat: Double, lon: Double, z: Double? = null) { cx = lonToX(lon); cy = latToY(lat); if (z != null) zoom = z.coerceIn(2.0, 19.0); fitted = true; invalidate() }

    /** Zoom so every marker is on screen (once, unless [force]). */
    fun fit(force: Boolean = false) {
        if ((fitted && !force) || markers.isEmpty() || width == 0) return
        val xs = markers.map { lonToX(it.lon) }; val ys = markers.map { latToY(it.lat) }
        cx = (xs.min() + xs.max()) / 2; cy = (ys.min() + ys.max()) / 2
        val spanX = max(1e-9, xs.max() - xs.min()); val spanY = max(1e-9, ys.max() - ys.min())
        val zx = ln((width * 0.6) / (spanX * TILE * density)) / ln(2.0)
        val zy = ln((height * 0.55) / (spanY * TILE * density)) / ln(2.0)
        zoom = min(15.5, min(zx, zy)).coerceIn(3.0, 17.0)    // not closer than a few streets when everyone is in one place
        if (markers.any { it.icon.isNotEmpty() }) cy -= 24 * density / worldPx()     // pins stand above their spot
        fitted = true
        invalidate()
    }

    override fun onSizeChanged(w: Int, h: Int, ow: Int, oh: Int) { super.onSizeChanged(w, h, ow, oh); fit() }

    // ------------------------------------------------------------------ gestures
    private val scaleDet = ScaleGestureDetector(ctx, object : ScaleGestureDetector.SimpleOnScaleGestureListener() {
        override fun onScale(d: ScaleGestureDetector): Boolean { zoomAround(d.focusX, d.focusY, ln(d.scaleFactor.toDouble()) / ln(2.0)); return true }
    })
    private val gestDet = GestureDetector(ctx, object : GestureDetector.SimpleOnGestureListener() {
        override fun onDown(e: MotionEvent) = true
        override fun onScroll(e1: MotionEvent?, e2: MotionEvent, dx: Float, dy: Float): Boolean {
            val wp = worldPx(); cx = (cx + dx / wp).let { it - floor(it) }; cy = (cy + dy / wp).coerceIn(0.0, 1.0); fitted = true; invalidate(); return true
        }
        override fun onDoubleTap(e: MotionEvent): Boolean { zoomAround(e.x, e.y, 1.0); return true }
        override fun onSingleTapConfirmed(e: MotionEvent): Boolean {
            val hit = markers.minByOrNull { m -> val (x, y) = screenOf(m.lat, m.lon); (x - e.x) * (x - e.x) + (y - e.y) * (y - e.y) } ?: return false
            val (x, y) = screenOf(hit.lat, hit.lon)
            if ((x - e.x) * (x - e.x) + (y - e.y) * (y - e.y) < (28 * density) * (28 * density)) { onMarkerTap?.invoke(hit); return true }
            return false
        }
    })

    private fun zoomAround(fx: Float, fy: Float, dz: Double) {
        val wp = worldPx()
        val wx = cx + (fx - width / 2.0) / wp; val wy = cy + (fy - height / 2.0) / wp
        zoom = (zoom + dz).coerceIn(2.0, 19.0)
        val wp2 = worldPx()
        cx = wx - (fx - width / 2.0) / wp2; cy = (wy - (fy - height / 2.0) / wp2).coerceIn(0.0, 1.0)
        fitted = true
        invalidate()
    }

    fun zoomBy(dz: Double) = zoomAround(width / 2f, height / 2f, dz)

    @SuppressLint("ClickableViewAccessibility")
    override fun onTouchEvent(e: MotionEvent): Boolean {
        parent?.requestDisallowInterceptTouchEvent(true)          // the page's scroll / swipe must not steal the map's drags
        scaleDet.onTouchEvent(e)
        if (!scaleDet.isInProgress) gestDet.onTouchEvent(e)
        return true
    }

    private fun screenOf(lat: Double, lon: Double): Pair<Float, Float> {
        val wp = worldPx()
        var dx = lonToX(lon) - cx
        if (dx > 0.5) dx -= 1.0 else if (dx < -0.5) dx += 1.0
        return (width / 2.0 + dx * wp).toFloat() to (height / 2.0 + (latToY(lat) - cy) * wp).toFloat()
    }

    // ------------------------------------------------------------------ drawing
    override fun onDraw(c: Canvas) {
        c.drawColor(if (style == "map") (if (dark) Color.rgb(14, 22, 36) else Color.rgb(226, 232, 238)) else Color.rgb(28, 34, 30))
        val z = floor(zoom).toInt().coerceIn(2, 19)
        val n = 1 shl z
        val scale = 2.0.pow(zoom - z) * density
        val tpx = TILE * scale
        val wpx = n * tpx
        val left = width / 2.0 - cx * wpx
        val top = height / 2.0 - cy * wpx
        val x0 = floor(-left / tpx).toInt(); val x1 = floor((width - left) / tpx).toInt()
        val y0 = max(0, floor(-top / tpx).toInt()); val y1 = min(n - 1, floor((height - top) / tpx).toInt())
        val dst = RectF()
        for (ty in y0..y1) for (tx in x0..x1) {
            val wx = ((tx % n) + n) % n
            dst.set((left + tx * tpx).toFloat(), (top + ty * tpx).toFloat(), (left + (tx + 1) * tpx).toFloat() + 0.5f, (top + (ty + 1) * tpx).toFloat() + 0.5f)
            for (layer in layers) {
                val bmp = tile(layer, z, wx, ty) ?: parentTile(layer, z, wx, ty, dst, c)
                if (bmp != null) c.drawBitmap(bmp, null, dst, paint)
            }
        }
        if (dark && style == "map") c.drawColor(Color.argb(70, 4, 10, 22))   // calmer street map in the dark theme
        // markers: accuracy circles first, then dots
        for (m in markers) {
            if (m.icon.isNotEmpty() && !m.me) continue                   // v1.4.5: only your own spot shows how exact it is
            val (x, y) = screenOf(m.lat, m.lon)
            val rPx = (m.accM / (40_075_016.0 * cos(Math.toRadians(m.lat))) * worldPx()).toFloat()
            if (rPx > 18 * density && rPx < width * 2) {
                paint.style = Paint.Style.FILL; paint.color = (m.color and 0x00FFFFFF) or 0x22000000; c.drawCircle(x, y, rPx, paint)
                paint.style = Paint.Style.STROKE; paint.strokeWidth = 1f * density; paint.color = (m.color and 0x00FFFFFF) or 0x66000000; c.drawCircle(x, y, rPx, paint)
            }
        }
        val spread = spreadBadges()
        for (m in markers.sortedBy { it.me }) {
            val (x, y) = screenOf(m.lat, m.lon)
            if (m.icon.isNotEmpty()) { drawBadge(c, m, x, y, spread[m.id] ?: 0f); continue }
            paint.style = Paint.Style.FILL
            paint.color = Color.argb(60, 0, 0, 0); c.drawCircle(x, y + 2 * density, 15 * density, paint)
            paint.color = Color.WHITE; c.drawCircle(x, y, 15 * density, paint)
            paint.color = m.color; c.drawCircle(x, y, 12.5f * density, paint)
            text.textAlign = Paint.Align.CENTER; text.color = Color.WHITE; text.textSize = 12f * density
            c.drawText(m.name.take(1).uppercase(), x, y + 4.3f * density, text)
            // name tag
            val label = if (m.me) "You" else m.name
            text.textSize = 11.5f * density
            val tw = text.measureText(label) + 14 * density
            val tag = RectF(x - tw / 2, y - 42 * density, x + tw / 2, y - 21 * density)
            paint.color = if (dark) Color.argb(235, 16, 24, 40) else Color.argb(240, 255, 255, 255)
            c.drawRoundRect(tag, 10 * density, 10 * density, paint)
            text.color = if (dark) Color.WHITE else Color.rgb(20, 24, 32)
            c.drawText(label, x, tag.bottom - 6.3f * density, text)
        }
        // attribution (required by the tile licence)
        text.textAlign = Paint.Align.RIGHT; text.textSize = 10f * density; text.isFakeBoldText = false
        val attr = if (style == "map") "© OpenStreetMap contributors" else "Esri, Maxar, Earthstar Geographics"
        val aw = text.measureText(attr)
        paint.style = Paint.Style.FILL; paint.color = Color.argb(170, 255, 255, 255)
        c.drawRect(width - aw - 10 * density, height - 17 * density, width.toFloat(), height.toFloat(), paint)
        text.color = Color.rgb(40, 44, 52)
        c.drawText(attr, width - 5 * density, height - 5 * density, text)
        text.isFakeBoldText = true
    }

    /** The mockup's pin: a white disc with a dark ring and the device icon in the accent colour, and a small dot on the exact spot below it. */
    /** Pins closer than a pin's width are fanned out side by side (each still points at its own spot). id → x offset. */
    private fun spreadBadges(): Map<String, Float> {
        val pins = markers.filter { it.icon.isNotEmpty() }.map { it.id to screenOf(it.lat, it.lon) }
        val out = HashMap<String, Float>()
        val gap = 50f * density
        val done = HashSet<String>()
        for ((id, p) in pins) {
            if (id in done) continue
            val group = pins.filter { (oid, q) -> oid !in done && kotlin.math.hypot(q.first - p.first, q.second - p.second) < gap }
            if (group.size < 2) continue
            group.forEachIndexed { i, (gid, _) -> out[gid] = (i - (group.size - 1) / 2f) * gap; done += gid }
        }
        return out
    }

    private fun drawBadge(c: Canvas, m: Marker, sx: Float, y: Float, dx: Float = 0f) {
        val r = 21f * density
        val x = sx + dx
        val cy = y - r - 7f * density - (if (dx != 0f) 6f * density else 0f)   // the badge stands above the spot it marks
        paint.style = Paint.Style.FILL
        paint.color = Color.argb(90, 0, 0, 0); c.drawCircle(x, cy + 2.5f * density, r + 3f * density, paint)
        paint.color = Color.rgb(16, 52, 48); c.drawCircle(x, cy, r + 3f * density, paint)             // the dark ring
        paint.color = Color.WHITE; c.drawCircle(x, cy, r, paint)
        paint.color = Color.rgb(16, 52, 48)
        val tip = android.graphics.Path().apply { moveTo(x - 6f * density, cy + r); lineTo(x + 6f * density, cy + r); lineTo(sx, y - 1.5f * density); close() }
        c.drawPath(tip, paint)
        paint.color = Color.WHITE; c.drawCircle(sx, y, 3.6f * density, paint)
        paint.color = Color.rgb(16, 52, 48); c.drawCircle(sx, y, 2.4f * density, paint)
        val d = icons.getOrPut(m.icon) { try { context.getDrawable(com.jarvis.assistant.ui.kit.Icons.res(context, m.icon))?.mutate() } catch (_: Exception) { null } }
        if (d != null) {
            d.setTint(m.color)
            val s = (12f * density).toInt()
            d.setBounds((x - s).toInt(), (cy - s).toInt(), (x + s).toInt(), (cy + s).toInt())
            d.draw(c)
        }
    }

    /** While a tile loads, a scaled piece of its parent keeps the map from flashing empty. */
    private fun parentTile(layer: String, z: Int, x: Int, y: Int, dst: RectF, c: Canvas): Bitmap? {
        if (z <= 2) return null
        val p = tiles.get("$layer/${z - 1}/${x / 2}/${y / 2}") ?: return null
        val src = android.graphics.Rect((x % 2) * 128, (y % 2) * 128, (x % 2) * 128 + 128, (y % 2) * 128 + 128)
        c.drawBitmap(p, src, dst, paint)
        return null
    }

    private fun tile(layer: String, z: Int, x: Int, y: Int): Bitmap? {
        val key = "$layer/$z/$x/$y"
        tiles.get(key)?.let { return it }
        if (key in loading || (failed[key] ?: 0L) > System.currentTimeMillis()) return null
        loading += key
        pool.execute {
            var bmp: Bitmap? = null
            try {
                val conn = URL(url(layer, z, x, y)).openConnection() as HttpURLConnection
                conn.setRequestProperty("User-Agent", "JARVIS-Android/1.4 (personal assistant; live location map)")
                conn.connectTimeout = 8000; conn.readTimeout = 10000
                if (conn.responseCode == 200) bmp = conn.inputStream.use { BitmapFactory.decodeStream(it) }
                conn.disconnect()
            } catch (_: Exception) { }
            main.post {
                loading -= key
                if (bmp != null) { tiles.put(key, bmp); invalidate() } else failed[key] = System.currentTimeMillis() + 15_000
            }
        }
        return null
    }
}
