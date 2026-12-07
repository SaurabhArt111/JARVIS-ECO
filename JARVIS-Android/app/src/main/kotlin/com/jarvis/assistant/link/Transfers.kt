package com.jarvis.assistant.link

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.content.Context
import android.os.Build
import android.view.View
import android.widget.LinearLayout
import android.widget.ProgressBar
import com.jarvis.assistant.R
import com.jarvis.assistant.ui.kit.MATCH
import com.jarvis.assistant.ui.kit.Themes
import com.jarvis.assistant.ui.kit.Ui
import com.jarvis.assistant.ui.kit.WRAP
import com.jarvis.assistant.ui.kit.collectWhileAttached
import com.jarvis.core.link.LinkClient

/**
 * v1.4.1: progress for files going between the phone and the PC, both ways.
 *  - [notify]: a notification with a progress bar per file (works with the app closed; called by LinkService for every change).
 *  - [card]: the same list inside the app (Home's PC card, PC link > Control / Files), with a bar that fills and a ✓ when done.
 */
object Transfers {
    private const val CH = "jarvis_files"
    private val shown = HashSet<String>()

    fun size(n: Long): String = when {
        n >= 1 shl 30 -> String.format("%.1f GB", n / (1 shl 30).toDouble())
        n >= 1 shl 20 -> String.format("%.1f MB", n / (1 shl 20).toDouble())
        n >= 1 shl 10 -> String.format("%.0f KB", n / 1024.0)
        else -> "$n B"
    }

    fun notify(ctx: Context, all: Map<String, LinkClient.Transfer>) {
        val nm = ctx.getSystemService(NotificationManager::class.java) ?: return
        try {
            nm.createNotificationChannel(NotificationChannel(CH, ctx.getString(R.string.xfer_channel), NotificationManager.IMPORTANCE_LOW).apply { setShowBadge(false) })
        } catch (_: Exception) { }
        for (id in shown.toList()) if (id !in all) { try { nm.cancel(id.hashCode()) } catch (_: Exception) { }; shown.remove(id) }
        for (t in all.values) {
            val title = ctx.getString(if (t.outgoing) (if (t.state == "done") R.string.xfer_sent else R.string.xfer_sending) else (if (t.state == "done") R.string.xfer_got else R.string.xfer_receiving), t.name)
            val b = (if (Build.VERSION.SDK_INT >= 26) Notification.Builder(ctx, CH) else @Suppress("DEPRECATION") Notification.Builder(ctx))
                .setSmallIcon(if (t.outgoing) R.drawable.ic_upload else R.drawable.ic_download)
                .setContentTitle(title)
                .setContentText(if (t.state == "running") "${size(t.done)} / ${size(t.size)} · ${t.text}" else t.text)
                .setOnlyAlertOnce(true)
                .setOngoing(t.state == "running")
                .setAutoCancel(t.state != "running")
            if (t.state == "running") b.setProgress(1000, (t.fraction * 1000).toInt(), t.size <= 0)
            try { nm.notify(t.id.hashCode(), b.build()); shown += t.id } catch (_: SecurityException) { }
        }
    }

    /** A card that lists the running transfers; hidden while there are none. */
    fun card(ui: Ui, link: LinkClient): View {
        val box = ui.card(padV = 12, gap = 10) {}
        box.visibility = View.GONE
        box.collectWhileAttached(link.transfers) { all ->
            box.removeAllViews()
            box.visibility = if (all.isEmpty()) View.GONE else View.VISIBLE
            for (t in all.values.sortedBy { it.startedMs }) {
                val done = t.state == "done"
                val failed = t.state == "failed"
                val bar = ProgressBar(box.context, null, android.R.attr.progressBarStyleHorizontal).apply {
                    max = 1000; progress = if (done) 1000 else (t.fraction * 1000).toInt(); isIndeterminate = t.state == "running" && t.done == 0L
                    progressTintList = android.content.res.ColorStateList.valueOf(if (failed) ui.pal.err else if (done) ui.pal.ok else ui.pal.accent)
                    progressBackgroundTintList = android.content.res.ColorStateList.valueOf(Themes.withAlpha(ui.pal.muted, 70))
                }
                val pct = if (done) "✓" else if (failed) "!" else "${(t.fraction * 100).toInt()}%"
                box.addView(ui.column(gap = 4) {
                    addView(ui.row(10) {
                        addView(ui.icon(if (t.outgoing) "upload" else "download", 18, if (failed) ui.pal.err else ui.pal.accent))
                        addView(ui.text(t.name, 14f, maxLines = 1), LinearLayout.LayoutParams(0, WRAP, 1f))
                        addView(ui.text(pct, 13f, if (done) ui.pal.ok else if (failed) ui.pal.err else ui.pal.muted, bold = true))
                    })
                    addView(bar, LinearLayout.LayoutParams(MATCH, ui.dp(6)))
                    addView(ui.muted(if (t.state == "running") "${size(t.done)} of ${size(t.size)} · ${t.text}" else t.text, 12f, maxLines = 1))
                })
            }
        }
        return box
    }
}
