package com.jarvis.assistant.voice

/** Progress of a model / voice pack download (see [VoicePackStore.download]). */
sealed class ModelProgress {
    data class Downloading(val fileName: String, val index: Int, val count: Int, val bytes: Long, val total: Long) : ModelProgress()
    object Verifying : ModelProgress()
    object Done : ModelProgress()
    data class Failed(val message: String) : ModelProgress()
}
