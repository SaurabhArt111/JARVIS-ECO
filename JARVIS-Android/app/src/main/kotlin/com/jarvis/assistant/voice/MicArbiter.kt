package com.jarvis.assistant.voice

import android.os.Handler
import android.os.Looper

/**
 * One owner for the microphone (v1.1). The wake-word listener keeps an AudioRecord open; when the chat, the assistant pill or JARVIS Live
 * start listening at the same time, Android hands one of them silence, which looked like "the mic doesn't work". Every listener now takes the
 * microphone through [acquire] / [release]: the wake word steps aside while someone else listens and comes back when the last one is done.
 */
object MicArbiter {
    private const val REASON = "ui-listening"
    private val main = Handler(Looper.getMainLooper())
    @Volatile var wake: WakeController? = null
    private var holders = 0

    fun acquire() = main.post { holders++; if (holders == 1) try { wake?.pause(REASON) } catch (_: Exception) { } }

    fun release() = main.post { if (holders > 0) holders--; if (holders == 0) try { wake?.resume(REASON) } catch (_: Exception) { } }

    /** True while somebody other than the wake word is listening. */
    val busy: Boolean get() = holders > 0
}
