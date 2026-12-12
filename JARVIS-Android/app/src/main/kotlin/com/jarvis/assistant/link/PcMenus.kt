package com.jarvis.assistant.link

import android.app.Activity
import android.widget.LinearLayout
import android.widget.SeekBar
import com.jarvis.assistant.R
import com.jarvis.assistant.di.AppContainer
import com.jarvis.assistant.ui.kit.Dialogs
import com.jarvis.assistant.ui.kit.MATCH
import com.jarvis.assistant.ui.kit.Ui
import com.jarvis.assistant.ui.kit.WRAP
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.launch

/**
 * v1.4.3 - long-press a PC button (Play/pause, Volume, Lock, Screenshot, Clipboard, File) for its other options in a bottom sheet.
 * The options go to the PC as plain requests ("put the PC to sleep"), so the PC's own checks and confirmations apply.
 */
object PcMenus {
    enum class Kind { MEDIA, VOLUME, POWER, SCREENSHOT, CLIPBOARD, FILE, WINDOWS, BARNDOOR, MAP }

    /** [nav] opens an app page ("link", "live_map") for the "show all" entries. */
    fun open(a: Activity, ui: Ui, c: AppContainer, scope: CoroutineScope, kind: Kind, nav: ((String) -> Unit)? = null, onPickFile: (() -> Unit)? = null) {
        Dialogs.sheet(a, ui) { box, dismiss ->
            val status = ui.muted("", 13f, maxLines = 3)
            fun say(text: String) { status.text = "…"; scope.launch { status.text = c.link.runOnPc(text, "text", 30_000).text } }
            fun tool(t: String, args: Map<String, Any?>) { status.text = "…"; scope.launch { status.text = c.link.toolOnPc(t, args).text } }
            fun item(icon: String, label: String, sub: String? = null, go: () -> Unit) = box.addView(ui.row(14) {
                setPadding(ui.dp(6), ui.dp(12), ui.dp(6), ui.dp(12)); isClickable = true; isFocusable = true; background = ui.ripple(null, 14)
                addView(ui.icon(icon, 22, ui.pal.accent))
                addView(ui.column(gap = 1) {
                    addView(ui.text(label, 15.5f, ui.pal.text))
                    if (sub != null) addView(ui.muted(sub, 12.5f))
                }, LinearLayout.LayoutParams(0, WRAP, 1f))
                setOnClickListener { go() }
            })
            val title = when (kind) {
                Kind.MEDIA -> R.string.pcm_media; Kind.VOLUME -> R.string.pcm_volume; Kind.POWER -> R.string.pcm_power
                Kind.SCREENSHOT -> R.string.pcm_shot; Kind.CLIPBOARD -> R.string.pcm_clip; Kind.FILE -> R.string.pcm_file
                Kind.WINDOWS -> R.string.home_t_windows; Kind.BARNDOOR -> R.string.home_t_barndoor; Kind.MAP -> R.string.home_t_map
            }
            box.addView(ui.text(a.getString(title), 18f, bold = true))
            box.addView(status)
            when (kind) {
                Kind.MEDIA -> {
                    item("skip-back", a.getString(R.string.sheet_prev)) { tool("media", mapOf("action" to "previous")) }
                    item("play", a.getString(R.string.sheet_play)) { tool("media", mapOf("action" to "toggle")) }
                    item("skip-forward", a.getString(R.string.sheet_next)) { tool("media", mapOf("action" to "next")) }
                    item("square", a.getString(R.string.pcm_stop)) { tool("media", mapOf("action" to "stop")) }
                    item("music", a.getString(R.string.pcm_whats_playing)) { say("what's playing") }
                }
                Kind.VOLUME -> {
                    val lab = ui.text(a.getString(R.string.sheet_volume), 14f, ui.pal.muted)
                    box.addView(lab)
                    box.addView(SeekBar(a).apply {
                        max = 100; progress = 50
                        progressTintList = android.content.res.ColorStateList.valueOf(ui.pal.accent); thumbTintList = android.content.res.ColorStateList.valueOf(ui.pal.accent)
                        setOnSeekBarChangeListener(object : SeekBar.OnSeekBarChangeListener {
                            override fun onProgressChanged(s: SeekBar?, p: Int, u: Boolean) { if (u) lab.text = a.getString(R.string.sheet_volume_n, p) }
                            override fun onStartTrackingTouch(s: SeekBar?) {}
                            override fun onStopTrackingTouch(s: SeekBar?) { tool("system", mapOf("action" to "volume_set", "value" to (s?.progress ?: 50))) }
                        })
                    }, LinearLayout.LayoutParams(MATCH, WRAP))
                    box.addView(ui.row(8) {
                        for (v in listOf(0, 25, 50, 75, 100)) addView(ui.chip(if (v == 0) a.getString(R.string.sheet_mute) else "$v%", false) {
                            if (v == 0) tool("system", mapOf("action" to "toggle_mute")) else tool("system", mapOf("action" to "volume_set", "value" to v))
                        })
                    })
                    item("volume-1", a.getString(R.string.link_act_vol_down)) { tool("system", mapOf("action" to "volume_down")) }
                    item("volume-2", a.getString(R.string.link_act_vol_up)) { tool("system", mapOf("action" to "volume_up")) }
                }
                Kind.POWER -> {
                    item("lock", a.getString(R.string.sheet_lock)) { tool("system", mapOf("action" to "lock")) }
                    item("monitor", a.getString(R.string.pcm_screen_off)) { tool("system", mapOf("action" to "screen_off")) }
                    item("moon", a.getString(R.string.pcm_sleep), a.getString(R.string.pcm_confirm_pc)) { say("put the PC to sleep") }
                    item("refresh_cw", a.getString(R.string.pcm_restart), a.getString(R.string.pcm_confirm_pc)) {
                        Dialogs.confirm(a, ui, a.getString(R.string.pcm_restart), a.getString(R.string.pcm_restart_q), a.getString(R.string.pcm_restart), danger = true) { say("restart the PC") }
                    }
                    item("zap", a.getString(R.string.pcm_shutdown), a.getString(R.string.pcm_confirm_pc)) {
                        Dialogs.confirm(a, ui, a.getString(R.string.pcm_shutdown), a.getString(R.string.pcm_shutdown_q), a.getString(R.string.pcm_shutdown), danger = true) { say("shut down the PC") }
                    }
                }
                Kind.SCREENSHOT -> {
                    item("camera", a.getString(R.string.pcm_shot_save)) { tool("system", mapOf("action" to "screenshot")) }
                    item("smartphone", a.getString(R.string.pcm_shot_send)) { say("take a screenshot and send it to my phone") }
                }
                Kind.CLIPBOARD -> {
                    item("upload", a.getString(R.string.pcm_clip_send)) {
                        a.startActivity(android.content.Intent(a, ShareToPcActivity::class.java).setAction(ShareToPcActivity.ACTION_SEND_CLIPBOARD))
                    }
                    item("download", a.getString(R.string.pcm_clip_get)) { say("send my clipboard to my phone") }
                }
                Kind.FILE -> {
                    item("upload", a.getString(R.string.home_t_file)) { dismiss(); onPickFile?.invoke() }
                    item("folder", a.getString(R.string.pcm_open_downloads)) { say("open my downloads folder") }
                    item("download", a.getString(R.string.pcm_get_latest)) { say("send the newest file in my downloads to my phone") }
                }
                Kind.WINDOWS -> {
                    item("monitor", a.getString(R.string.pcm_win_all)) { dismiss(); com.jarvis.assistant.ui.link.LinkScreen.startTab = "control"; nav?.invoke("link") }
                    item("minus", a.getString(R.string.pcm_win_desktop)) { say("show the desktop") }
                    item("maximize_2", a.getString(R.string.pcm_win_restore)) { say("restore all windows") }
                    item("columns", a.getString(R.string.pcm_win_side)) { say("put the two most recent windows side by side") }
                    item("layers", a.getString(R.string.pcm_win_switch)) { say("switch to the previous window") }
                }
                Kind.BARNDOOR -> {
                    item("lock", a.getString(R.string.band_lock)) {
                        Dialogs.confirm(a, ui, a.getString(R.string.band_lock), a.getString(R.string.band_lock_confirm, c.link.pcName()), a.getString(R.string.band_lock), danger = true) {
                            status.text = "…"; scope.launch { status.text = c.link.bandoor("lock").text }
                        }
                    }
                    item("unlock", a.getString(R.string.band_unlock)) { status.text = "…"; scope.launch { status.text = c.link.bandoor("unlock").text } }
                    item("info", a.getString(R.string.pcm_band_status)) { status.text = "…"; scope.launch { status.text = c.link.bandoor("status").text } }
                    item("settings", a.getString(R.string.pcm_band_more)) { dismiss(); com.jarvis.assistant.ui.link.LinkScreen.startTab = "control"; nav?.invoke("link") }
                }
                Kind.MAP -> {
                    item("map-pin", a.getString(R.string.pcm_map_open)) { dismiss(); nav?.invoke("live_map") }
                    item("monitor", a.getString(R.string.pcm_map_pc)) { say("where is my PC") }
                    item("smartphone", a.getString(R.string.pcm_map_ring)) { dismiss(); nav?.invoke("live_map") }
                }
            }
        }
    }
}
