package com.jarvis.assistant.link

import android.app.Activity
import android.widget.LinearLayout
import android.widget.SeekBar
import com.jarvis.assistant.R
import com.jarvis.assistant.di.AppContainer
import com.jarvis.assistant.ui.kit.Dialogs
import com.jarvis.assistant.ui.kit.MATCH
import com.jarvis.assistant.ui.kit.Themes
import com.jarvis.assistant.ui.kit.Ui
import com.jarvis.assistant.ui.kit.WRAP
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.launch

/**
 * v1.4.2 - the PC's everyday controls in one bottom sheet (from Home's PC card, its ⋯ button or a long press): media, a volume slider, lock,
 * the open windows (bring to front / minimise), send clipboard / file, Barndoor - without going Home › Your PC › a tab.
 */
object PcSheet {
    fun show(a: Activity, ui: Ui, c: AppContainer, scope: CoroutineScope, open: (String) -> Unit) {
        Dialogs.sheet(a, ui) { box, dismiss ->
            val status = ui.muted("", 12.5f, maxLines = 2)
            fun run(tool: String, args: Map<String, Any?>) {
                status.text = "…"
                scope.launch { status.text = c.link.toolOnPc(tool, args).text }
            }
            box.addView(ui.row(10) {
                addView(ui.icon("monitor", 22, ui.pal.accent))
                addView(ui.column(gap = 0) {
                    addView(ui.text(c.link.pcName().ifBlank { a.getString(R.string.sheet_pc) }, 17f, bold = true, maxLines = 1))
                    addView(status)
                }, LinearLayout.LayoutParams(0, WRAP, 1f))
            })
            fun iconRow(vararg items: Triple<String, String, () -> Unit>) = box.addView(ui.row(6) {
                items.forEach { (icon, label, go) ->
                    addView(ui.column(gap = 4) {
                        gravity = android.view.Gravity.CENTER_HORIZONTAL
                        setPadding(0, ui.dp(10), 0, ui.dp(8)); isClickable = true; isFocusable = true; contentDescription = label
                        background = ui.rounded(Themes.withAlpha(ui.pal.accent, 22), 16)
                        addView(ui.icon(icon, 20, ui.pal.text))
                        addView(ui.text(label, 11.5f, ui.pal.muted, maxLines = 1, center = true))
                        setOnClickListener { go() }
                    }, LinearLayout.LayoutParams(0, WRAP, 1f))
                }
            })
            iconRow(Triple("skip-back", a.getString(R.string.sheet_prev)) { run("media", mapOf("action" to "previous")) },
                Triple("play", a.getString(R.string.sheet_play)) { run("media", mapOf("action" to "toggle")) },
                Triple("skip-forward", a.getString(R.string.sheet_next)) { run("media", mapOf("action" to "next")) },
                Triple("volume-x", a.getString(R.string.sheet_mute)) { run("system", mapOf("action" to "toggle_mute")) })
            // volume slider (sent when released)
            val volLabel = ui.text(a.getString(R.string.sheet_volume), 13.5f, ui.pal.muted)
            box.addView(volLabel)
            box.addView(SeekBar(a).apply {
                max = 100; progress = 50
                progressTintList = android.content.res.ColorStateList.valueOf(ui.pal.accent); thumbTintList = android.content.res.ColorStateList.valueOf(ui.pal.accent)
                setOnSeekBarChangeListener(object : SeekBar.OnSeekBarChangeListener {
                    override fun onProgressChanged(s: SeekBar?, p: Int, fromUser: Boolean) { if (fromUser) volLabel.text = a.getString(R.string.sheet_volume_n, p) }
                    override fun onStartTrackingTouch(s: SeekBar?) {}
                    override fun onStopTrackingTouch(s: SeekBar?) { run("system", mapOf("action" to "volume_set", "value" to (s?.progress ?: 50))) }
                })
            }, LinearLayout.LayoutParams(MATCH, WRAP))
            iconRow(Triple("lock", a.getString(R.string.sheet_lock)) { run("system", mapOf("action" to "lock")) },
                Triple("clipboard", a.getString(R.string.home_t_clip)) {
                    a.startActivity(android.content.Intent(a, ShareToPcActivity::class.java).setAction(ShareToPcActivity.ACTION_SEND_CLIPBOARD))
                },
                Triple("shield", a.getString(R.string.home_t_barndoor)) { dismiss(); com.jarvis.assistant.ui.link.LinkScreen.startTab = "control"; open("link") },
                Triple("map-pin", a.getString(R.string.home_t_map)) { dismiss(); open("live_map") })
            // the open windows: tap = bring to front, – = minimise
            box.addView(ui.sectionHeader(a.getString(R.string.win_section)))
            val wins = ui.column(gap = 4)
            box.addView(wins)
            wins.addView(ui.muted(a.getString(R.string.win_loading), 12.5f))
            scope.launch {
                val r = c.link.toolOnPc("pc_windows", mapOf("action" to "list", "icons" to true))
                wins.removeAllViews()
                if (!r.ok) { wins.addView(ui.muted(r.text, 12.5f)); return@launch }
                @Suppress("UNCHECKED_CAST")
                val list = (r.data["windows"] as? List<Map<String, Any?>>).orEmpty().take(6)
                @Suppress("UNCHECKED_CAST")
                (r.data["icons"] as? Map<String, Any?>)?.forEach { (k, v) ->
                    if (!com.jarvis.assistant.ui.link.LinkScreen.winIcons.containsKey(k)) try {
                        val b = android.util.Base64.decode(v.toString(), android.util.Base64.DEFAULT)
                        android.graphics.BitmapFactory.decodeByteArray(b, 0, b.size)?.let { com.jarvis.assistant.ui.link.LinkScreen.winIcons[k] = it }
                    } catch (_: Exception) { }
                }
                for (w in list) {
                    val id = (w["id"] as? Number)?.toLong() ?: continue
                    val name = (w["name"] ?: w["app"])?.toString().orEmpty()
                    wins.addView(ui.row(10) {
                        setPadding(ui.dp(8), ui.dp(6), ui.dp(4), ui.dp(6)); isClickable = true; background = ui.ripple(null, 12)
                        val bmp = com.jarvis.assistant.ui.link.LinkScreen.winIcons[w["icon"]?.toString().orEmpty()]
                        addView(if (bmp != null) android.widget.ImageView(a).apply { setImageBitmap(bmp) } else ui.icon("monitor", 20, ui.pal.muted),
                            LinearLayout.LayoutParams(ui.dp(24), ui.dp(24)))
                        addView(ui.column(gap = 0) {
                            addView(ui.text(name, 14f, bold = true, maxLines = 1))
                            addView(ui.muted(w["title"]?.toString().orEmpty(), 12f, maxLines = 1))
                        }, LinearLayout.LayoutParams(0, WRAP, 1f))
                        addView(ui.iconButton("minus", a.getString(R.string.win_min), ui.pal.muted, 18) { run("pc_windows", mapOf("action" to "minimize", "id" to id, "icons" to false)) })
                        setOnClickListener { run("pc_windows", mapOf("action" to "focus", "id" to id, "icons" to false)) }
                    })
                }
                if (list.isEmpty()) wins.addView(ui.muted(a.getString(R.string.win_none), 12.5f))
            }
            box.addView(ui.button(a.getString(R.string.sheet_more), Ui.Kind.GHOST, "sliders") { dismiss(); com.jarvis.assistant.ui.link.LinkScreen.startTab = "control"; open("link") })
        }
    }
}
