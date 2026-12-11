package com.jarvis.assistant.ui.kit

import android.content.Context
import android.graphics.Color
import android.opengl.GLES20
import android.opengl.GLSurfaceView
import android.view.Choreographer
import com.jarvis.core.engine.EngineState
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.nio.FloatBuffer
import javax.microedition.khronos.egl.EGLConfig
import javax.microedition.khronos.opengles.GL10

/**
 * v1.4.2 - the Phosphor orb: a ray-marched swirling ring of light (the "Phosphor" shader, same as the PC's Phosphor style).
 * Listening / speaking brighten it with the voice level and stir it up; thinking spins it faster. It renders at a reduced size and is scaled up
 * by the display hardware (the shader is heavy), at most 30 frames a second, and only while it is on screen.
 */
class PhosphorOrbView(context: Context, private val bg: Int, private val tint: Int = Color.WHITE) : GLSurfaceView(context) {
    var mode: EngineState = EngineState.IDLE
    var level: Float = 0f
        set(v) { field = v.coerceIn(0f, 1f) }

    private var clock = 0f
    private var boost = 0f
    private var lastNs = 0L
    private var ticking = false

    private val tick = object : Choreographer.FrameCallback {
        var lastDraw = 0L
        override fun doFrame(t: Long) {
            if (!ticking) return
            if (t - lastDraw >= 32_000_000L) { lastDraw = t; requestRender() }
            Choreographer.getInstance().postFrameCallback(this)
        }
    }

    init {
        setEGLContextClientVersion(2)
        setRenderer(R())
        renderMode = RENDERMODE_WHEN_DIRTY
    }

    override fun onSizeChanged(w: Int, h: Int, ow: Int, oh: Int) {
        super.onSizeChanged(w, h, ow, oh)
        // render ~40 % of the pixels' width and height; the compositor scales it up smoothly
        if (w > 0 && h > 0) holder.setFixedSize((w * 0.42f).toInt().coerceAtLeast(64), (h * 0.42f).toInt().coerceAtLeast(64))
    }

    override fun onAttachedToWindow() { super.onAttachedToWindow(); ticking = true; Choreographer.getInstance().postFrameCallback(tick) }
    override fun onDetachedFromWindow() { ticking = false; super.onDetachedFromWindow() }

    private inner class R : Renderer {
        private var prog = 0
        private val uni = HashMap<String, Int>()
        private val tri: FloatBuffer = ByteBuffer.allocateDirect(6 * 4).order(ByteOrder.nativeOrder()).asFloatBuffer().apply { put(floatArrayOf(-1f, -1f, 3f, -1f, -1f, 3f)); position(0) }
        private var w = 1; private var h = 1

        override fun onSurfaceCreated(gl: GL10?, config: EGLConfig?) {
            val vs = compile(GLES20.GL_VERTEX_SHADER, VERT); val fs = compile(GLES20.GL_FRAGMENT_SHADER, FRAG)
            prog = GLES20.glCreateProgram()
            GLES20.glAttachShader(prog, vs); GLES20.glAttachShader(prog, fs)
            GLES20.glBindAttribLocation(prog, 0, "aPos")
            GLES20.glLinkProgram(prog)
            for (n in listOf("uRes", "uTime", "uBg", "uBase", "uSpread", "uRadius", "uDist", "uTurb", "uGain")) uni[n] = GLES20.glGetUniformLocation(prog, n)
        }

        override fun onSurfaceChanged(gl: GL10?, width: Int, height: Int) { w = width; h = height; GLES20.glViewport(0, 0, width, height) }

        override fun onDrawFrame(gl: GL10?) {
            val now = System.nanoTime()
            val dt = if (lastNs == 0L) 0f else ((now - lastNs) / 1e9f).coerceIn(0f, 0.05f)
            lastNs = now
            val want = if (mode == EngineState.LISTENING || mode == EngineState.SPEAKING) 0.25f + (level * 3f).coerceAtMost(1f) * 0.75f else 0f
            boost += (want - boost) * (dt * 6f).coerceAtMost(1f)
            clock = (clock + dt * 2f * (if (mode == EngineState.THINKING) 1.9f else 1f)) % 6.2831855f
            GLES20.glUseProgram(prog)
            GLES20.glUniform2f(uni["uRes"]!!, w.toFloat(), h.toFloat())
            GLES20.glUniform1f(uni["uTime"]!!, clock)
            GLES20.glUniform3f(uni["uBg"]!!, Color.red(bg) / 255f, Color.green(bg) / 255f, Color.blue(bg) / 255f)
            GLES20.glUniform3f(uni["uBase"]!!, Color.red(tint) / 255f, Color.green(tint) / 255f, Color.blue(tint) / 255f)
            GLES20.glUniform1f(uni["uSpread"]!!, 1f)
            GLES20.glUniform1f(uni["uRadius"]!!, 6f)
            GLES20.glUniform1f(uni["uDist"]!!, 12f)
            GLES20.glUniform1f(uni["uTurb"]!!, 0.49f + 0.35f * boost)
            GLES20.glUniform1f(uni["uGain"]!!, 1.76f / 3e4f * (1f + 0.9f * boost))
            GLES20.glEnableVertexAttribArray(0)
            GLES20.glVertexAttribPointer(0, 2, GLES20.GL_FLOAT, false, 0, tri)
            GLES20.glDrawArrays(GLES20.GL_TRIANGLES, 0, 3)
        }

        private fun compile(type: Int, src: String): Int {
            val s = GLES20.glCreateShader(type); GLES20.glShaderSource(s, src); GLES20.glCompileShader(s); return s
        }
    }

    companion object {
        const val VERT = "attribute vec2 aPos;\nvoid main() { gl_Position = vec4(aPos, 0.0, 1.0); }\n"
        const val FRAG = """
#ifdef GL_FRAGMENT_PRECISION_HIGH
precision highp float;
#else
precision mediump float;
#endif
uniform vec2 uRes; uniform float uTime; uniform vec3 uBg; uniform vec3 uBase;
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
    float cover = max(max(glow.r, glow.g), glow.b);
    gl_FragColor = vec4(uBg * (1.0 - cover) + glow, 1.0);
}
"""
    }
}
