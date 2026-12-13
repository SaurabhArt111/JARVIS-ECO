package com.jarvis.assistant.ui.kit

import android.content.Context
import android.graphics.Color
import android.graphics.SurfaceTexture
import android.opengl.EGL14
import android.opengl.EGLConfig
import android.opengl.GLES20
import android.view.TextureView
import android.view.View
import com.jarvis.core.engine.EngineState
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.nio.FloatBuffer

/**
 * The Phosphor orb: a ray-marched swirling ring of light (the same shader as the PC's Phosphor style).
 * v1.4.3: no background at all - it is drawn into a see-through TextureView, so only the glow shows on the page (no black box), and it moves
 * and clips with the page like any other view. Renders on its own GL thread at a reduced size (scaled up when shown), at most 30 fps,
 * and only while it is on screen. Listening / speaking brighten and stir it; thinking spins it faster.
 */
class PhosphorOrbView(context: Context, private val tint: Int = Color.WHITE) : TextureView(context), TextureView.SurfaceTextureListener, Orb {
    @Volatile override var mode: EngineState = EngineState.IDLE
    @Volatile override var level: Float = 0f
        set(v) { field = v.coerceIn(0f, 1f) }
    override val view: View get() = this

    private var gl: GlThread? = null

    init {
        isOpaque = false
        surfaceTextureListener = this
    }

    private fun bw(w: Int) = (w * scale).toInt().coerceAtLeast(48)
    private fun bh(h: Int) = (h * scale).toInt().coerceAtLeast(48)

    override fun onSurfaceTextureAvailable(st: SurfaceTexture, w: Int, h: Int) {
        st.setDefaultBufferSize(bw(w), bh(h))
        gl = GlThread(st).also { it.paused = !isShown; it.start() }
    }

    @Volatile private var scale = 0.42f
    override fun onSurfaceTextureSizeChanged(st: SurfaceTexture, w: Int, h: Int) { st.setDefaultBufferSize(bw(w), bh(h)) }

    override fun onSurfaceTextureDestroyed(st: SurfaceTexture): Boolean {
        gl?.let { it.running = false; it.join(600) }
        gl = null
        return true
    }

    override fun onSurfaceTextureUpdated(st: SurfaceTexture) {}

    override fun onVisibilityAggregated(isVisible: Boolean) { super.onVisibilityAggregated(isVisible); gl?.paused = !isVisible }

    private inner class GlThread(private val st: SurfaceTexture) : Thread("phosphor-orb") {
        @Volatile var running = true
        @Volatile var paused = false
        private var clock = 0f
        private var boost = 0f

        override fun run() {
            // v1.4.4: the orb is decoration - speech recognition and the UI always get the CPU first
            try { android.os.Process.setThreadPriority(android.os.Process.THREAD_PRIORITY_LOWEST) } catch (_: Exception) { }
            val dpy = EGL14.eglGetDisplay(EGL14.EGL_DEFAULT_DISPLAY)
            val ver = IntArray(2)
            if (!EGL14.eglInitialize(dpy, ver, 0, ver, 1)) return
            val attrs = intArrayOf(EGL14.EGL_RED_SIZE, 8, EGL14.EGL_GREEN_SIZE, 8, EGL14.EGL_BLUE_SIZE, 8, EGL14.EGL_ALPHA_SIZE, 8,
                EGL14.EGL_RENDERABLE_TYPE, EGL14.EGL_OPENGL_ES2_BIT, EGL14.EGL_SURFACE_TYPE, EGL14.EGL_WINDOW_BIT, EGL14.EGL_NONE)
            val cfgs = arrayOfNulls<EGLConfig>(1); val n = IntArray(1)
            if (!EGL14.eglChooseConfig(dpy, attrs, 0, cfgs, 0, 1, n, 0) || n[0] == 0) return
            val ctx = EGL14.eglCreateContext(dpy, cfgs[0], EGL14.EGL_NO_CONTEXT, intArrayOf(EGL14.EGL_CONTEXT_CLIENT_VERSION, 2, EGL14.EGL_NONE), 0)
            val surf = EGL14.eglCreateWindowSurface(dpy, cfgs[0], st, intArrayOf(EGL14.EGL_NONE), 0)
            if (ctx == EGL14.EGL_NO_CONTEXT || surf == EGL14.EGL_NO_SURFACE || !EGL14.eglMakeCurrent(dpy, surf, surf, ctx)) {
                if (surf != EGL14.EGL_NO_SURFACE) EGL14.eglDestroySurface(dpy, surf)
                if (ctx != EGL14.EGL_NO_CONTEXT) EGL14.eglDestroyContext(dpy, ctx)
                return
            }
            try { loop(dpy, surf) } catch (_: Throwable) { } finally {
                EGL14.eglMakeCurrent(dpy, EGL14.EGL_NO_SURFACE, EGL14.EGL_NO_SURFACE, EGL14.EGL_NO_CONTEXT)
                EGL14.eglDestroySurface(dpy, surf)
                EGL14.eglDestroyContext(dpy, ctx)
                EGL14.eglReleaseThread()
            }
        }

        private fun loop(dpy: android.opengl.EGLDisplay, surf: android.opengl.EGLSurface) {
            val prog = GLES20.glCreateProgram()
            GLES20.glAttachShader(prog, compile(GLES20.GL_VERTEX_SHADER, VERT)); GLES20.glAttachShader(prog, compile(GLES20.GL_FRAGMENT_SHADER, FRAG))
            GLES20.glBindAttribLocation(prog, 0, "aPos")
            GLES20.glLinkProgram(prog)
            val uni = HashMap<String, Int>()
            for (k in listOf("uRes", "uTime", "uBase", "uSpread", "uRadius", "uDist", "uTurb", "uGain")) uni[k] = GLES20.glGetUniformLocation(prog, k)
            val tri: FloatBuffer = ByteBuffer.allocateDirect(6 * 4).order(ByteOrder.nativeOrder()).asFloatBuffer().apply { put(floatArrayOf(-1f, -1f, 3f, -1f, -1f, 3f)); position(0) }
            GLES20.glDisable(GLES20.GL_BLEND)
            // software GL (emulators, some cheap phones) runs the shader on the CPU: draw smaller and less often there
            val renderer = (GLES20.glGetString(GLES20.GL_RENDERER) ?: "").lowercase()
            val software = listOf("swiftshader", "llvmpipe", "softpipe", "android emulator", "goldfish").any { it in renderer }
            if (software) post { scale = 0.26f; surfaceTexture?.setDefaultBufferSize(bw(width), bh(height)) }
            val pm = context.getSystemService(android.os.PowerManager::class.java)
            val baseMs = if (software) 66L else 40L
            val size = IntArray(1)
            var last = System.nanoTime()
            while (running) {
                if (paused) { sleep(120); last = System.nanoTime(); continue }
                val start = System.nanoTime()
                val dt = ((start - last) / 1e9f).coerceIn(0f, 0.05f); last = start
                val m = mode
                val want = if (m == EngineState.LISTENING || m == EngineState.SPEAKING) 0.25f + (level * 3f).coerceAtMost(1f) * 0.75f else 0f
                boost += (want - boost) * (dt * 6f).coerceAtMost(1f)
                clock = (clock + dt * 2f * (if (m == EngineState.THINKING) 1.9f else 1f)) % 6.2831855f
                EGL14.eglQuerySurface(dpy, surf, EGL14.EGL_WIDTH, size, 0); val w = size[0]
                EGL14.eglQuerySurface(dpy, surf, EGL14.EGL_HEIGHT, size, 0); val h = size[0]
                GLES20.glViewport(0, 0, w, h)
                GLES20.glUseProgram(prog)
                GLES20.glUniform2f(uni["uRes"]!!, w.toFloat(), h.toFloat())
                GLES20.glUniform1f(uni["uTime"]!!, clock)
                GLES20.glUniform3f(uni["uBase"]!!, Color.red(tint) / 255f, Color.green(tint) / 255f, Color.blue(tint) / 255f)
                GLES20.glUniform1f(uni["uSpread"]!!, 1f)
                GLES20.glUniform1f(uni["uRadius"]!!, 6f)
                GLES20.glUniform1f(uni["uDist"]!!, 12f)
                GLES20.glUniform1f(uni["uTurb"]!!, 0.49f + 0.35f * boost)
                GLES20.glUniform1f(uni["uGain"]!!, 1.76f / 3e4f * (1f + 0.9f * boost))
                GLES20.glEnableVertexAttribArray(0)
                GLES20.glVertexAttribPointer(0, 2, GLES20.GL_FLOAT, false, 0, tri)
                GLES20.glDrawArrays(GLES20.GL_TRIANGLES, 0, 3)
                if (!EGL14.eglSwapBuffers(dpy, surf)) break
                val spent = (System.nanoTime() - start) / 1_000_000L
                // v1.4.6: idle or Battery Saver → fewer frames (the idle swirl is slow anyway)
                val frameMs = baseMs * (if (pm?.isPowerSaveMode == true) 2 else 1) * (if (m == EngineState.IDLE) 2 else 1) / 1
                if (spent < frameMs) sleep(frameMs - spent)
            }
        }

        private fun compile(type: Int, src: String): Int {
            val s = GLES20.glCreateShader(type); GLES20.glShaderSource(s, src); GLES20.glCompileShader(s); return s
        }
    }

    companion object {
        const val VERT = "attribute vec2 aPos;\nvoid main() { gl_Position = vec4(aPos, 0.0, 1.0); }\n"
        /** The output is premultiplied: colour = the glow, alpha = how much it covers, so the page shows through everywhere else. */
        const val FRAG = """
#ifdef GL_FRAGMENT_PRECISION_HIGH
precision highp float;
#else
precision mediump float;
#endif
uniform vec2 uRes; uniform float uTime; uniform vec3 uBase;
uniform float uSpread; uniform float uRadius; uniform float uDist; uniform float uTurb; uniform float uGain;
vec3 tanh3(vec3 x) { vec3 e = exp(-2.0 * abs(x)); return sign(x) * (1.0 - e) / (1.0 + e); }
void main() {
    vec3 dir = normalize(vec3(2.0 * gl_FragCoord.xy - uRes, 1.0 - uRes.y));
    vec3 acc = vec3(0.0); float z = 0.0; float d = 0.0; float s = 0.0;
    for (int i = 0; i < 80; i++) {
        vec3 p = z * dir;
        vec3 a = normalize(cos(vec3(1.0, 2.0, 0.0) + uTime - d * 8.0));
        p.z += uDist;
        a = a * dot(a, p) - cross(a, p);
        for (float k = 2.0; k < 10.0; k += 1.0) { a += uTurb * sin(a * k + uTime).yzx / k; }
        s = a.y;
        d = max(1e-6, 0.1 * abs(length(p) - uRadius) + 0.04 * abs(s));
        z += d;
        acc += (cos(s + vec3(0.0, 1.0, 2.0) * uSpread) + 1.0) / d * z;
    }
    vec3 glow = tanh3(acc * uBase * uGain);
    // v1.4.4: the faint haze everywhere made a visible box - cut the floor and fade out towards the edge, so only the ring of light remains
    vec2 q = (gl_FragCoord.xy - 0.5 * uRes) / (0.5 * min(uRes.x, uRes.y));
    float fade = 1.0 - smoothstep(0.80, 1.0, length(q));
    glow = max(glow - 0.09, 0.0) * (1.0 / 0.91) * fade;
    float cover = clamp(max(max(glow.r, glow.g), glow.b) * 1.1, 0.0, 1.0);
    gl_FragColor = vec4(min(glow, vec3(cover)), cover);
}
"""
    }
}
