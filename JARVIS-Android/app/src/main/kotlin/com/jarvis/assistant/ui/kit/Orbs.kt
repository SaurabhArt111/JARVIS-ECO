package com.jarvis.assistant.ui.kit

import android.content.Context
import android.graphics.BlendMode
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.LinearGradient
import android.graphics.Paint
import android.graphics.Path
import android.graphics.PorterDuff
import android.graphics.PorterDuffXfermode
import android.graphics.RadialGradient
import android.graphics.RectF
import android.graphics.Shader
import android.os.Build
import android.os.SystemClock
import android.provider.Settings as AndroidSettings
import android.view.View
import com.jarvis.core.engine.EngineState
import kotlin.math.PI
import kotlin.math.cos
import kotlin.math.min
import kotlin.math.sin
import kotlin.math.sqrt

/** v1.4.3 - every orb style (Home, the quick-assist bar, …) behind one small interface. */
interface Orb {
    var mode: EngineState
    /** 0..1 microphone / voice loudness. */
    var level: Float
    val view: View
}

object Orbs {
    /** Settings key values, in the order they are offered. */
    val STYLES = listOf("classic", "phosphor", "particles", "glass", "aura")

    /** The quick-assist bar's orb: Settings "PillOrb" = same (as Home) | none | a style. */
    fun forPill(settings: com.jarvis.core.settings.Settings): String {
        val p = settings.get("PillOrb", "same").lowercase()
        return if (p == "same") settings.get("OrbStyle", "classic").lowercase() else p
    }

    fun create(ctx: Context, style: String, accent: Int, accent2: Int, err: Int, darkPage: Boolean = true, phosphorTint: Int = Color.WHITE): Orb = when (style.lowercase()) {
        "phosphor" -> PhosphorOrbView(ctx, if (darkPage) phosphorTint else accent)
        "particles" -> ParticlesOrb(ctx, accent, accent2).also { it.darkPage = darkPage }
        "glass" -> GlassOrb(ctx, accent, accent2).also { it.darkPage = darkPage }
        "aura" -> AuraOrb(ctx, accent, accent2).also { it.darkPage = darkPage }
        else -> OrbView(ctx).apply { setColors(accent, accent2, err) }
    }
}

/** Shared plumbing for the canvas-drawn orbs: runs only while on screen, eases the level, stays still when Android's animations are off. */
abstract class CanvasOrb(ctx: Context, protected val accent: Int, protected val accent2: Int) : View(ctx), Orb {
    override var mode: EngineState = EngineState.IDLE
        set(v) { field = v; invalidate() }
    override var level: Float = 0f
        set(v) { field = v.coerceIn(0f, 1f) }
    override val view: View get() = this

    private var running = false
    private var animationsOn = true
    private var lastNs = 0L
    /** Seconds of animation, sped up while thinking. */
    protected var clock = 0f
    /** 0..1: how lively the orb is right now (voice level while listening / speaking, a little while thinking). */
    protected var energy = 0f

    override fun onAttachedToWindow() {
        super.onAttachedToWindow()
        animationsOn = try { AndroidSettings.Global.getFloat(context.contentResolver, AndroidSettings.Global.ANIMATOR_DURATION_SCALE, 1f) > 0f } catch (e: Exception) { true }
        running = true; lastNs = 0L; invalidate()
    }
    override fun onDetachedFromWindow() { running = false; super.onDetachedFromWindow() }
    override fun onVisibilityAggregated(isVisible: Boolean) { super.onVisibilityAggregated(isVisible); running = isVisible && isAttachedToWindow; if (running) invalidate() }

    private var saverCheckedAt = 0L
    private var saver = false
    protected fun powerSave(): Boolean {
        val now = SystemClock.uptimeMillis()
        if (now - saverCheckedAt > 5_000) { saverCheckedAt = now; saver = try { context.getSystemService(android.os.PowerManager::class.java)?.isPowerSaveMode == true } catch (_: Exception) { false } }
        return saver
    }

    final override fun onDraw(canvas: Canvas) {
        val r = min(width, height) / 2f
        if (r <= 0f) return
        val now = System.nanoTime()
        val dt = if (lastNs == 0L || !animationsOn) 0f else ((now - lastNs) / 1e9f).coerceIn(0f, 0.05f)
        lastNs = now
        val want = when (mode) {
            EngineState.LISTENING -> 0.15f + (level * 2.5f).coerceAtMost(1f) * 0.85f
            EngineState.SPEAKING -> 0.35f + 0.25f * (sin(SystemClock.uptimeMillis() / 160.0).toFloat() * 0.5f + 0.5f) + level * 0.4f
            EngineState.THINKING -> 0.3f
            else -> 0f
        }
        energy += (want.coerceAtMost(1f) - energy) * (dt * 7f).coerceAtMost(1f)
        clock += dt * (if (mode == EngineState.THINKING) 2.2f else 1f)
        paint(canvas, width / 2f, height / 2f, r)
        // ~30 fps is plenty and leaves the CPU to speech recognition; 15 fps in Battery Saver (v1.4.6)
        if (running && animationsOn) postInvalidateDelayed(if (powerSave()) 66 else 33)
    }

    protected abstract fun paint(c: Canvas, cx: Float, cy: Float, r: Float)

    protected fun withA(c: Int, a: Int) = Color.argb(a.coerceIn(0, 255), Color.red(c), Color.green(c), Color.blue(c))
    protected fun mix(a: Int, b: Int, t: Float) = Color.rgb(
        (Color.red(a) + (Color.red(b) - Color.red(a)) * t).toInt(), (Color.green(a) + (Color.green(b) - Color.green(a)) * t).toInt(),
        (Color.blue(a) + (Color.blue(b) - Color.blue(a)) * t).toInt())
    /** Drawn on a dark page? Then light adds up (glowier); on a light page plain blending keeps the colours visible. */
    var darkPage = true

    protected fun blend(p: Paint) {
        if (Build.VERSION.SDK_INT >= 29) p.blendMode = if (darkPage) BlendMode.PLUS else null
        else p.xfermode = if (darkPage) PorterDuffXfermode(PorterDuff.Mode.ADD) else null
    }
}

/** A slowly turning sphere of glowing dots (like the PC's Particles orb). The voice makes the dots ripple outwards. */
class ParticlesOrb(ctx: Context, accent: Int, accent2: Int) : CanvasOrb(ctx, accent, accent2) {
    private val n = 340
    private val px = FloatArray(n); private val py = FloatArray(n); private val pz = FloatArray(n); private val seed = FloatArray(n)
    private val dot = Paint(Paint.ANTI_ALIAS_FLAG)
    private val halo = Paint(Paint.ANTI_ALIAS_FLAG)
    private var haloR = 0f

    init {
        val golden = PI * (3.0 - sqrt(5.0))
        for (i in 0 until n) {                                // evenly spread points on a sphere (Fibonacci lattice)
            val y = 1f - 2f * (i + 0.5f) / n
            val rr = sqrt(1f - y * y)
            val th = (golden * i).toFloat()
            px[i] = cos(th) * rr; py[i] = y; pz[i] = sin(th) * rr; seed[i] = (i * 0.618034f) % 1f * 6.2831855f
        }
    }

    override fun paint(c: Canvas, cx: Float, cy: Float, r: Float) {
        val R = r * 0.62f * (1f + 0.10f * energy)
        if (haloR != r) { haloR = r; halo.shader = RadialGradient(0f, 0f, r, intArrayOf(withA(accent, 70), withA(accent2, 0)), floatArrayOf(0.25f, 1f), Shader.TileMode.CLAMP) }
        c.save(); c.translate(cx, cy)
        halo.alpha = (120 + 135 * energy).toInt()
        c.drawCircle(0f, 0f, r, halo)
        val a = clock * 0.45f; val ca = cos(a); val sa = sin(a)
        val tilt = 0.42f; val ct = cos(tilt); val st = sin(tilt)
        val dotR = r * 0.022f
        for (i in 0 until n) {
            var x = px[i]; var y = py[i]; var z = pz[i]
            val wob = 1f + energy * 0.22f * sin(seed[i] + clock * 5f)          // the voice pushes the dots in and out
            x *= wob; y *= wob; z *= wob
            val x1 = x * ca + z * sa; val z1 = -x * sa + z * ca               // spin around Y
            val y2 = y * ct - z1 * st; val z2 = y * st + z1 * ct              // tilt towards the viewer
            val persp = 2.6f / (2.6f + z2)
            val depth = (1f - z2) * 0.5f                                       // 1 = front, 0 = back
            dot.color = mix(accent2, accent, (py[i] + 1f) * 0.5f)
            dot.alpha = (40 + 215 * depth * depth).toInt()
            c.drawCircle(x1 * R * persp, y2 * R * persp, dotR * (0.45f + 0.9f * depth) * persp, dot)
        }
        c.restore()
    }
}

/** A glass sphere: coloured light swirling inside, a bright rim and a highlight. The voice speeds up and brightens the swirl. */
class GlassOrb(ctx: Context, accent: Int, accent2: Int) : CanvasOrb(ctx, accent, accent2) {
    private val glow = Paint(Paint.ANTI_ALIAS_FLAG)
    private val body = Paint(Paint.ANTI_ALIAS_FLAG)
    private val blob = Paint(Paint.ANTI_ALIAS_FLAG)
    private val rim = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.STROKE }
    private val shine = Paint(Paint.ANTI_ALIAS_FLAG)
    private val clip = Path()
    private val oval = RectF()
    private var builtR = 0f
    private lateinit var blobA: RadialGradient
    private lateinit var blobB: RadialGradient

    private fun build(R: Float) {
        builtR = R
        glow.shader = RadialGradient(0f, 0f, R * 1.6f, intArrayOf(withA(accent, 80), withA(accent, 0)), floatArrayOf(0.55f, 1f), Shader.TileMode.CLAMP)
        body.shader = RadialGradient(-R * 0.25f, -R * 0.3f, R * 1.3f, intArrayOf(withA(Color.WHITE, 26), withA(accent2, 30), withA(accent, 120)), floatArrayOf(0f, 0.62f, 1f), Shader.TileMode.CLAMP)
        blobA = RadialGradient(0f, 0f, R * 0.75f, intArrayOf(withA(accent, 200), withA(accent, 0)), null, Shader.TileMode.CLAMP)
        blobB = RadialGradient(0f, 0f, R * 0.7f, intArrayOf(withA(accent2, 190), withA(accent2, 0)), null, Shader.TileMode.CLAMP)
        rim.strokeWidth = R * 0.035f
        rim.shader = LinearGradient(-R, -R, R, R, intArrayOf(withA(Color.WHITE, 170), withA(Color.WHITE, 20), withA(accent, 150)), null, Shader.TileMode.CLAMP)
        shine.shader = RadialGradient(0f, 0f, R * 0.42f, intArrayOf(withA(Color.WHITE, 150), withA(Color.WHITE, 0)), null, Shader.TileMode.CLAMP)
        clip.reset(); clip.addCircle(0f, 0f, R, Path.Direction.CW)
    }

    override fun paint(c: Canvas, cx: Float, cy: Float, r: Float) {
        val R = r * 0.6f
        if (R != builtR) build(R)
        blend(blob)
        val s = 1f + 0.06f * energy
        c.save(); c.translate(cx, cy); c.scale(s, s)
        glow.alpha = (150 + 105 * energy).toInt()
        c.drawCircle(0f, 0f, R * 1.6f, glow)
        c.drawCircle(0f, 0f, R, body)
        c.save(); c.clipPath(clip)
        val t = clock * (0.7f + 1.6f * energy)
        for ((k, g) in listOf(0 to blobA, 1 to blobB, 2 to blobA)) {
            val ph = t * (if (k == 1) -1.15f else 0.9f) + k * 2.1f
            c.save(); c.translate(cos(ph) * R * 0.42f, sin(ph * 1.3f) * R * 0.38f)
            blob.shader = g; blob.alpha = (150 + 105 * energy).toInt()
            c.drawCircle(0f, 0f, R * 0.75f, blob)
            c.restore()
        }
        c.restore()
        c.drawCircle(0f, 0f, R, rim)
        c.save(); c.translate(-R * 0.34f, -R * 0.4f); c.scale(1.25f, 0.8f)
        c.drawCircle(0f, 0f, R * 0.42f, shine)
        c.restore()
        oval.set(-R * 0.55f, R * 0.52f, R * 0.55f, R * 0.78f)              // soft reflected light at the bottom
        shine.alpha = 60; c.drawOval(oval, shine); shine.alpha = 255
        c.restore()
    }
}

/** Soft clouds of colour drifting around a bright core, like an aurora. The voice makes them bloom. */
class AuraOrb(ctx: Context, accent: Int, accent2: Int) : CanvasOrb(ctx, accent, accent2) {
    private val cloud = Paint(Paint.ANTI_ALIAS_FLAG)
    private val core = Paint(Paint.ANTI_ALIAS_FLAG)
    private var builtR = 0f
    private val shaders = ArrayList<RadialGradient>()

    private fun build(r: Float) {
        builtR = r; shaders.clear()
        val third = mix(accent, accent2, 0.5f)
        for (col in listOf(accent, accent2, third, Color.rgb(0xB4, 0x8C, 0xFF)))
            shaders += RadialGradient(0f, 0f, r * 0.62f, intArrayOf(withA(col, 150), withA(col, 50), withA(col, 0)), floatArrayOf(0f, 0.5f, 1f), Shader.TileMode.CLAMP)
        core.shader = RadialGradient(0f, 0f, r * 0.3f, intArrayOf(withA(Color.WHITE, 235), withA(accent, 150), withA(accent, 0)), floatArrayOf(0f, 0.4f, 1f), Shader.TileMode.CLAMP)
    }

    override fun paint(c: Canvas, cx: Float, cy: Float, r: Float) {
        if (r != builtR) build(r)
        blend(cloud)
        c.save(); c.translate(cx, cy)
        val bloom = 1f + 0.35f * energy
        shaders.forEachIndexed { i, g ->
            val ph = clock * (0.35f + 0.12f * i) * (if (i % 2 == 0) 1f else -1f) + i * 1.57f
            val dist = r * (0.2f + 0.08f * sin(clock * 0.9f + i)) * bloom
            c.save(); c.translate(cos(ph) * dist, sin(ph) * dist * 0.85f)
            val s = (0.85f + 0.15f * sin(clock * 1.3f + i * 2f)) * bloom
            c.scale(s, s)
            cloud.shader = g; cloud.alpha = (170 + 85 * energy).toInt()
            c.drawCircle(0f, 0f, r * 0.62f, cloud)
            c.restore()
        }
        val cs = 0.9f + 0.25f * energy + 0.05f * sin(clock * 2f)
        c.scale(cs, cs)
        c.drawCircle(0f, 0f, r * 0.3f, core)
        c.restore()
    }
}
