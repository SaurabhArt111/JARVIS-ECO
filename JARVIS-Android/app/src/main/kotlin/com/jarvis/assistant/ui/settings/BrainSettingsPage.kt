package com.jarvis.assistant.ui.settings

import android.content.ContentValues
import android.provider.MediaStore
import android.widget.LinearLayout
import com.jarvis.assistant.R
import com.jarvis.assistant.ui.kit.Dialogs
import com.jarvis.core.settings.Keys
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File
import java.util.zip.ZipEntry
import java.util.zip.ZipOutputStream

/** Settings › Brain: memory on/off, the daily log, learning from conversations, how much memory each AI request carries, and exporting the vault. */
class BrainSettingsPage : SettingsPage() {
    override val id = "settings:brain"
    override fun title() = s(R.string.brain_settings)

    override fun fill(c: LinearLayout) {
        c.group(s(R.string.brain_settings)) {
            flag(s(R.string.brain_enabled), s(R.string.brain_enabled_sub), Keys.BRAIN_ENABLED, true)
            flag(s(R.string.brain_daily_log), s(R.string.brain_daily_log_sub), Keys.BRAIN_DAILY_LOG, true)
            flag(s(R.string.brain_learn), s(R.string.brain_learn_sub), Keys.BRAIN_AUTO_LEARN, false)
            choice(s(R.string.brain_chars), Keys.BRAIN_PROMPT_CHARS, listOf("600", "900", "1500", "2500").map { it to it }, "900", s(R.string.brain_chars_sub))
        }
        c.group {
            link(s(R.string.brain_open), null, "database") { (activity as? com.jarvis.assistant.ui.kit.PageOpener)?.openPage("brain") }
            link(s(R.string.brain_export), s(R.string.brain_export_sub), "download") { export() }
        }
    }

    private fun export() {
        val root = app.brain.vault.root
        viewScope.launch {
            val name = "JARVIS-Brain-${java.time.LocalDate.now()}.zip"
            val ok = withContext(Dispatchers.IO) {
                try {
                    val values = ContentValues().apply {
                        put(MediaStore.MediaColumns.DISPLAY_NAME, name)
                        put(MediaStore.MediaColumns.MIME_TYPE, "application/zip")
                        put(MediaStore.MediaColumns.RELATIVE_PATH, "Documents/JARVIS")
                    }
                    val uri = activity.contentResolver.insert(MediaStore.Files.getContentUri("external"), values) ?: return@withContext false
                    activity.contentResolver.openOutputStream(uri)?.use { os ->
                        ZipOutputStream(os).use { zip ->
                            root.walkTopDown().filter { it.isFile && !it.path.contains("${File.separator}.jarvis${File.separator}") }.forEach { f ->
                                zip.putNextEntry(ZipEntry("JARVIS Brain/" + f.relativeTo(root).invariantSeparatorsPath))
                                f.inputStream().use { it.copyTo(zip) }
                                zip.closeEntry()
                            }
                        }
                    } ?: return@withContext false
                    true
                } catch (e: Exception) { false }
            }
            Dialogs.message(activity, ui, s(R.string.brain_export), if (ok) s(R.string.brain_exported, name) else "Export failed.")
        }
    }
}
