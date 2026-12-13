package com.jarvis.assistant.ui.map

import android.content.Intent
import android.graphics.Color
import android.view.Gravity
import android.view.View
import android.widget.FrameLayout
import android.widget.LinearLayout
import com.jarvis.assistant.R
import com.jarvis.assistant.ui.kit.Dialogs
import com.jarvis.assistant.ui.kit.MATCH
import com.jarvis.assistant.ui.kit.Themes
import com.jarvis.assistant.ui.kit.Ui
import com.jarvis.assistant.ui.kit.WRAP
import com.jarvis.assistant.ui.settings.SettingsPage
import com.jarvis.core.link.LocationGroups
import com.jarvis.core.settings.Keys
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch

/**
 * v1.4.5 - redesigned after the user's mockup: big satellite map, round buttons, a dark panel of "… live location" rows.
 * v1.4.1 - Live location, WhatsApp style: a map with everyone in your group (and your PC), "Share live location" for 15 min / 1 h / 8 h,
 * a countdown while you share, Stop, the group code to give to others, and per person: distance, "updated 1 min ago", centre and directions.
 * Positions travel end-to-end encrypted through your JARVIS Server (Backend/LocationGroups); the map pictures come from OpenStreetMap.
 */
class LiveMapScreen : SettingsPage() {
    override val id = "live_map"
    override fun title() = s(R.string.map_title)

    private var poll: Job? = null
    private var pickedMinutes = 60
    private val palette = listOf(0xFF22D3EE.toInt(), 0xFFF59E0B.toInt(), 0xFFA78BFA.toInt(), 0xFF34D399.toInt(), 0xFFF472B6.toInt(), 0xFF60A5FA.toInt())

    private fun ago(ms: Long?): String {
        if (ms == null || ms <= 0) return ""
        val m = ((System.currentTimeMillis() - ms) / 60_000).coerceAtLeast(0)
        return when { m < 1 -> s(R.string.map_now); m < 60 -> s(R.string.map_min_ago, m); else -> s(R.string.map_h_ago, m / 60) }
    }

    /** "Updated just now" / "Updated 3 min ago". */
    private fun agoCap(ms: Long): String = (ago(ms).ifBlank { s(R.string.map_now) }).replaceFirstChar { it.uppercase() }

    private fun dist(m: Double): String = if (m < 1000) "${m.toInt()} m" else String.format("%.1f km", m / 1000)

    override fun fill(c: LinearLayout) {
        val dm = activity.resources.displayMetrics
        val dark = ui.pal.dark
        // ---------------------------------------------------------------- v1.4.5 layout (the mockup): a big satellite map, two round buttons,
        // and a panel under it with one row per live location ("Phone's live location · Updated just now · Stop sharing")
        val map = MapView(activity, dark, ui.pal.accent).apply { style = settings.get("MapStyle", "satellite") }
        val r = ui.dp(24).toFloat()
        val mapBox = FrameLayout(activity).apply {
            background = android.graphics.drawable.GradientDrawable().apply { setColor(ui.pal.panel); cornerRadii = floatArrayOf(r, r, r, r, 0f, 0f, 0f, 0f) }
            clipToOutline = true
            addView(map, FrameLayout.LayoutParams(MATCH, MATCH))
            val ctl = ui.column(gap = 10).apply { setPadding(ui.dp(12), ui.dp(12), ui.dp(12), ui.dp(12)) }
            fun round(icon: String, desc: String, go: () -> Unit) = ctl.addView(ui.iconButton(icon, desc, Color.rgb(20, 24, 28), 20) { go() }.apply {
                background = android.graphics.drawable.GradientDrawable().apply { shape = android.graphics.drawable.GradientDrawable.OVAL; setColor(Color.argb(240, 255, 255, 255)) }
                elevation = ui.dp(3).toFloat(); tooltipText = desc
            }, LinearLayout.LayoutParams(ui.dp(46), ui.dp(46)))
            round("crosshair", s(R.string.map_center_me)) { map.markers.firstOrNull { it.me }?.let { map.centerOn(it.lat, it.lon, 17.0) } ?: map.fit(force = true) }
            round("rotate-ccw", s(R.string.map_fit)) { map.fit(force = true) }
            round("layers", s(R.string.map_layers)) {
                map.style = if (map.style == "map") "satellite" else "map"; settings.set("MapStyle", map.style)
            }
            addView(ctl, FrameLayout.LayoutParams(WRAP, WRAP, Gravity.END or Gravity.TOP))
        }
        c.addView(mapBox, LinearLayout.LayoutParams(MATCH, (dm.heightPixels * 0.56).toInt()))
        val panel = ui.column(padH = 0, padV = 6, gap = 0).apply {
            background = android.graphics.drawable.GradientDrawable().apply {
                setColor(if (dark) Color.rgb(17, 20, 24) else ui.pal.panel); cornerRadii = floatArrayOf(0f, 0f, 0f, 0f, r, r, r, r)
            }
        }
        c.addView(panel, LinearLayout.LayoutParams(MATCH, WRAP).apply { topMargin = 0 })
        val note = ui.muted("", 12.5f).apply { setPadding(ui.dp(6), ui.dp(6), ui.dp(6), 0) }
        c.addView(note)

        fun until() = settings.get(Keys.LOCATION_SHARE_UNTIL).toLongOrNull() ?: 0L
        var me: com.jarvis.core.ports.GeoFix? = null
        var meAt = 0L
        var pc: com.jarvis.core.ports.GeoFix? = null
        var pcAt = 0L
        var members: List<Map<String, Any?>> = emptyList()
        var lastPc = 0L

        /** Share for 15 min / 1 h / 8 h, and the group code (copy / send / join) - in a bottom sheet. */
        fun shareSheet(render: () -> Unit) = Dialogs.sheet(activity, ui) { box, dismiss ->
            box.addView(ui.text(s(R.string.map_share_title), 18f, bold = true))
            val chips = ui.row(8)
            fun chips() {
                chips.removeAllViews()
                for ((label, mins) in listOf(s(R.string.map_15m) to 15, s(R.string.map_1h) to 60, s(R.string.map_8h) to 480))
                    chips.addView(ui.chip(label, pickedMinutes == mins) { pickedMinutes = mins; chips() })
            }
            chips(); box.addView(chips)
            box.addView(ui.button(s(R.string.map_share), Ui.Kind.PRIMARY, "navigation") {
                dismiss()
                viewScope.launch {
                    val res = app.extras.shareLocation(pickedMinutes, settings.get(Keys.LOCATION_GROUP))
                    if (res.ok) settings.set("LocationShareTotalMs", (pickedMinutes * 60_000L).toString())
                    note.text = res.message; render()
                }
            })
            val code = settings.get(Keys.LOCATION_GROUP)
            box.addView(ui.row(8) {
                addView(ui.column(gap = 1) {
                    addView(ui.muted(s(R.string.loc_code).uppercase(), 11f))
                    addView(ui.text(code.ifBlank { s(R.string.map_no_group) }, 15f, mono = code.isNotBlank()))
                }, LinearLayout.LayoutParams(0, WRAP, 1f))
                if (code.isNotBlank()) {
                    addView(ui.iconButton("copy", s(R.string.map_copy), ui.pal.text, 18) {
                        activity.getSystemService(android.content.ClipboardManager::class.java)?.setPrimaryClip(android.content.ClipData.newPlainText("JARVIS group", code))
                        com.jarvis.assistant.link.LinkUi.received(activity, s(R.string.map_copied))
                    })
                    addView(ui.iconButton("share-2", s(R.string.map_send_code), ui.pal.text, 18) {
                        activity.startActivityOrToast(Intent.createChooser(Intent(Intent.ACTION_SEND).setType("text/plain")
                            .putExtra(Intent.EXTRA_TEXT, s(R.string.map_invite, code)), s(R.string.map_send_code)))
                    })
                }
                addView(ui.iconButton("edit", s(R.string.map_join), ui.pal.text, 18) {
                    Dialogs.input(activity, ui, s(R.string.map_join), "7KQ4-M2XP-9RTA", code) { v ->
                        val t = LocationGroups.pretty(v.trim())
                        if (LocationGroups.isValid(t)) { settings.set(Keys.LOCATION_GROUP, t); dismiss(); refreshNow() } else note.text = s(R.string.map_bad_code)
                    }
                })
            })
            ui.hint(box, s(R.string.loc_section_sub), box)
        }

        fun row(icon: String, iconTint: Int, title: String, sub: String, action: String? = null, actionColor: Int = ui.pal.accent, onAction: (() -> Unit)? = null, onTap: (() -> Unit)? = null) =
            panel.addView(ui.row(14) {
                setPadding(ui.dp(18), ui.dp(12), ui.dp(14), ui.dp(12))
                addView(android.widget.FrameLayout(activity).apply {
                    background = android.graphics.drawable.GradientDrawable().apply { shape = android.graphics.drawable.GradientDrawable.OVAL; setColor(Color.WHITE) }
                    addView(ui.icon(icon, 22, iconTint), FrameLayout.LayoutParams(ui.dp(22), ui.dp(22), Gravity.CENTER))
                }, LinearLayout.LayoutParams(ui.dp(46), ui.dp(46)))
                addView(ui.column(gap = 2) {
                    addView(ui.text(title, 16f, if (dark) Color.WHITE else ui.pal.text, maxLines = 1))
                    addView(ui.muted(sub, 13f, maxLines = 2))
                }, LinearLayout.LayoutParams(0, WRAP, 1f))
                if (action != null) addView(ui.text(action, 14.5f, actionColor, bold = true).apply {
                    setPadding(ui.dp(10), ui.dp(10), ui.dp(4), ui.dp(10)); isClickable = true; background = ui.ripple(null, 12)
                    setOnClickListener { onAction?.invoke() }
                })
                if (onTap != null) { isClickable = true; background = ui.ripple(null, 0); setOnClickListener { onTap() } }
            })

        fun render() {
            val list = ArrayList<MapView.Marker>()
            me?.let { list += MapView.Marker("me", s(R.string.map_you), it.lat, it.lon, it.accM, ui.pal.accent, me = true, icon = "smartphone") }
            members.filter { it["me"] != true && it["pc"] != true }.forEachIndexed { i, m ->
                list += MapView.Marker("m$i", m["name"].toString(), m["lat"] as Double, m["lon"] as Double, 30.0, palette[(i + 1) % palette.size], sub = ago(m["at"] as? Long), icon = "user")
            }
            pc?.let { list += MapView.Marker("pc", app.link.pcName().ifBlank { "PC" }, it.lat, it.lon, it.accM, ui.pal.accent, sub = it.src, icon = "monitor") }
            map.markers = list
            map.fit()

            panel.removeAllViews()
            val sharing = until() > System.currentTimeMillis()
            // this phone
            when {
                !app.extras.locationPermitted() -> row("smartphone", ui.pal.accent, s(R.string.map_row_phone), s(R.string.map_need_permission), s(R.string.loc_permission_short), ui.pal.accent, {
                    activity.requestPermissions(arrayOf(android.Manifest.permission.ACCESS_FINE_LOCATION, android.Manifest.permission.ACCESS_COARSE_LOCATION), 7301)
                })
                else -> {
                    val left = until() - System.currentTimeMillis()
                    val mins = (left / 60_000).toInt() + 1
                    val sub = when {
                        sharing -> agoCap(meAt) + " · " + (if (mins >= 60 && mins % 60 == 0) s(R.string.map_left_hours, mins / 60) else if (mins >= 60) s(R.string.map_left_h, mins / 60, mins % 60) else s(R.string.map_left_m, mins))
                        me != null -> s(R.string.map_not_shared_seen, ago(meAt).ifBlank { s(R.string.map_now) }.removePrefix("updated ").removePrefix("Updated "))
                        else -> s(R.string.map_finding)
                    }
                    row("smartphone", ui.pal.accent, s(R.string.map_row_phone), sub,
                        if (sharing) s(R.string.map_stop) else s(R.string.map_share_short), if (sharing) ui.pal.err else ui.pal.accent,
                        { if (sharing) viewScope.launch { val res = app.extras.stopSharing(); note.text = res.message; refreshNow() } else shareSheet { refreshNow() } },
                        { me?.let { map.centerOn(it.lat, it.lon, 17.0) } })
                }
            }
            // the PC
            pc?.let { f ->
                val sub = if (f.src == "ip") s(R.string.map_pc_rough_row) else agoCap(pcAt) +
                    (me?.let { m -> " · " + s(R.string.map_away, dist(MapView.distanceM(m.lat, m.lon, f.lat, f.lon))) } ?: "")
                val pcShares = members.any { it["pc"] == true }
                row("monitor", ui.pal.accent, s(R.string.map_row_pc), if (pcShares) sub + " · " + s(R.string.map_pc_in_group) else sub, null, onTap = { map.centerOn(f.lat, f.lon, 17.0) })
            }
            // everyone else in the group
            for (mk in list.filter { it.id.startsWith("m") }) {
                val sub = listOfNotNull(mk.sub.takeIf { it.isNotBlank() }?.replaceFirstChar { it.uppercase() },
                    me?.let { s(R.string.map_away, dist(MapView.distanceM(it.lat, it.lon, mk.lat, mk.lon))) }).joinToString(" · ")
                row("user", mk.color, if (mk.name.equals("you", true)) s(R.string.map_row_you) else s(R.string.map_row_person, mk.name), sub, s(R.string.map_directions_short), ui.pal.accent, {
                    activity.startActivityOrToast(Intent(Intent.ACTION_VIEW, android.net.Uri.parse("https://www.google.com/maps/dir/?api=1&destination=${mk.lat},${mk.lon}")))
                }, { map.centerOn(mk.lat, mk.lon, 17.0) })
            }
            // the group: code and share options
            val code = settings.get(Keys.LOCATION_GROUP)
            row("user", ui.pal.muted, s(R.string.map_group_row), code.ifBlank { s(R.string.map_no_group) }, s(R.string.map_group_manage), ui.pal.accent, { shareSheet { refreshNow() } })
        }
        map.onMarkerTap = { mk -> map.centerOn(mk.lat, mk.lon, 17.0); note.text = listOf(if (mk.me) s(R.string.map_you) else mk.name, mk.sub).filter { it.isNotBlank() }.joinToString(" · ") }
        render()

        poll?.cancel()
        poll = viewScope.launch {
            var first = true
            while (isActive) {
                // the first fix is a fresh GPS reading (an old cached network fix can be far off); later ones may reuse a recent one
                if (app.extras.locationPermitted()) app.extras.location(fresh = first).first?.let { me = it; meAt = if (it.atMs > 0) it.atMs else System.currentTimeMillis() }
                first = false
                if (settings.get(Keys.LOCATION_GROUP).isNotBlank()) {
                    val (ms, why) = app.extras.groupMembers(settings.get(Keys.LOCATION_GROUP))
                    members = ms
                    if (ms.isEmpty() && why.isNotBlank()) note.text = if (Regex("(?i)connect|timeout|unreachable|failed to|refused|resolve").containsMatchIn(why))
                        s(R.string.map_no_server) else why
                }
                if (app.link.connected() && System.currentTimeMillis() - lastPc > 120_000) {
                    lastPc = System.currentTimeMillis()
                    app.extras.pcLocation().first?.let { pc = it; pcAt = if (it.atMs > 0) it.atMs else System.currentTimeMillis() }
                }
                render()
                delay(10_000)
            }
        }
    }

    private fun refreshNow() { host.rebuild() }

    override fun onHidden() { poll?.cancel(); poll = null }
}
