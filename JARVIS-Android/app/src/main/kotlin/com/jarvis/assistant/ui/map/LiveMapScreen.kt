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

    private fun dist(m: Double): String = if (m < 1000) "${m.toInt()} m" else String.format("%.1f km", m / 1000)

    override fun fill(c: LinearLayout) {
        val dm = activity.resources.displayMetrics
        val map = MapView(activity, ui.pal.dark, ui.pal.accent)
        val mapBox = FrameLayout(activity).apply {
            background = ui.rounded(ui.pal.panel, 22); clipToOutline = true
            addView(map, FrameLayout.LayoutParams(MATCH, MATCH))
            val ctl = ui.column(gap = 6).apply { setPadding(ui.dp(8), ui.dp(8), ui.dp(8), ui.dp(8)) }
            fun ctlBtn(icon: String, desc: String, go: () -> Unit) = ctl.addView(ui.iconButton(icon, desc, ui.pal.text, 18) { go() }.apply {
                background = ui.rounded(if (ui.pal.dark) Color.argb(225, 16, 24, 40) else Color.argb(235, 255, 255, 255), 20)
            }, LinearLayout.LayoutParams(ui.dp(40), ui.dp(40)))
            ctlBtn("plus", s(R.string.map_zoom_in)) { map.zoomBy(1.0) }
            ctlBtn("minus", s(R.string.map_zoom_out)) { map.zoomBy(-1.0) }
            ctlBtn("target", s(R.string.map_fit)) { map.fit(force = true) }
            addView(ctl, FrameLayout.LayoutParams(WRAP, WRAP, Gravity.END or Gravity.TOP))
        }
        c.addView(mapBox, LinearLayout.LayoutParams(MATCH, (dm.heightPixels * 0.46).toInt()))

        // ---- share / stop (the WhatsApp card)
        val shareCard = ui.card(gap = 10) {}
        c.addView(shareCard)
        val people = ui.column(gap = 0)
        c.addView(ui.sectionHeader(s(R.string.map_people)))
        c.addView(ui.card(padH = 0, padV = 4, gap = 0) { addView(people) })
        val note = ui.muted("", 12.5f)
        c.addView(note)

        fun until() = settings.get(Keys.LOCATION_SHARE_UNTIL).toLongOrNull() ?: 0L
        fun fillShare() {
            shareCard.removeAllViews()
            val left = until() - System.currentTimeMillis()
            if (!app.extras.locationPermitted()) {
                shareCard.addView(ui.muted(s(R.string.loc_permission_sub), 13.5f))
                shareCard.addView(ui.button(s(R.string.loc_permission), Ui.Kind.PRIMARY, "map-pin") {
                    activity.requestPermissions(arrayOf(android.Manifest.permission.ACCESS_FINE_LOCATION, android.Manifest.permission.ACCESS_COARSE_LOCATION), 7301)
                })
                return
            }
            if (left > 0) {
                val mins = (left / 60_000).toInt() + 1
                shareCard.addView(ui.row(12) {
                    addView(ui.iconBadge("navigation", ui.pal.ok, 40))
                    addView(ui.column(gap = 2) {
                        addView(ui.text(s(R.string.map_sharing), 16f, bold = true))
                        addView(ui.muted(if (mins >= 60) s(R.string.map_left_h, mins / 60, mins % 60) else s(R.string.map_left_m, mins), 13f))
                    }, LinearLayout.LayoutParams(0, WRAP, 1f))
                })
                val bar = android.widget.ProgressBar(activity, null, android.R.attr.progressBarStyleHorizontal).apply {
                    max = 1000
                    val total = (settings.get("LocationShareTotalMs").toLongOrNull() ?: left).coerceAtLeast(left)
                    progress = (1000 * left / total.coerceAtLeast(1)).toInt()
                    progressTintList = android.content.res.ColorStateList.valueOf(ui.pal.ok)
                    progressBackgroundTintList = android.content.res.ColorStateList.valueOf(Themes.withAlpha(ui.pal.muted, 70))
                }
                shareCard.addView(bar, LinearLayout.LayoutParams(MATCH, ui.dp(5)))
                shareCard.addView(ui.button(s(R.string.map_stop), Ui.Kind.DANGER, "x") {
                    viewScope.launch { val r = app.extras.stopSharing(); note.text = r.message; fillShare() }
                })
            } else {
                shareCard.addView(ui.text(s(R.string.map_share_title), 16f, bold = true))
                shareCard.addView(ui.muted(s(R.string.loc_section_sub), 12.5f))
                val chips = ui.row(8)
                fun chip(label: String, minutes: Int) = chips.addView(ui.chip(label, pickedMinutes == minutes) { pickedMinutes = minutes; fillShare() })
                chip(s(R.string.map_15m), 15); chip(s(R.string.map_1h), 60); chip(s(R.string.map_8h), 480)
                shareCard.addView(chips)
                shareCard.addView(ui.button(s(R.string.map_share), Ui.Kind.PRIMARY, "navigation") {
                    viewScope.launch {
                        val r = app.extras.shareLocation(pickedMinutes, settings.get(Keys.LOCATION_GROUP))
                        if (r.ok) settings.set("LocationShareTotalMs", (pickedMinutes * 60_000L).toString())
                        note.text = r.message
                        fillShare()
                    }
                })
            }
            // group code: copy / send / join
            val code = settings.get(Keys.LOCATION_GROUP)
            shareCard.addView(ui.row(8) {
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
                        try { LocationGroups.derive(t); settings.set(Keys.LOCATION_GROUP, t); fillShare(); refreshNow() } catch (e: Exception) { note.text = e.message ?: "?" }
                    }
                })
            })
        }
        fillShare()

        var me: com.jarvis.core.ports.GeoFix? = null
        var pc: com.jarvis.core.ports.GeoFix? = null
        var members: List<Map<String, Any?>> = emptyList()
        var lastPc = 0L

        fun render() {
            val list = ArrayList<MapView.Marker>()
            me?.let { list += MapView.Marker("me", app.settings.userName().ifBlank { "Me" }, it.lat, it.lon, it.accM, ui.pal.accent, me = true) }
            members.filter { it["me"] != true }.forEachIndexed { i, m ->
                list += MapView.Marker("m$i", m["name"].toString(), m["lat"] as Double, m["lon"] as Double, 30.0, palette[(i + 1) % palette.size], sub = ago(m["at"] as? Long))
            }
            pc?.let { list += MapView.Marker("pc", app.link.pcName().ifBlank { "PC" }, it.lat, it.lon, it.accM, 0xFF94A3B8.toInt(), sub = it.src) }
            map.markers = list
            map.fit()
            people.removeAllViews()
            if (list.isEmpty()) { people.addView(ui.muted(s(R.string.map_nobody), 13.5f).apply { setPadding(ui.dp(16), ui.dp(12), ui.dp(16), ui.dp(12)) }); return }
            for (mk in list) {
                val bits = ArrayList<String>()
                if (!mk.me) me?.let { bits += s(R.string.map_away, dist(MapView.distanceM(it.lat, it.lon, mk.lat, mk.lon))) }
                if (mk.id == "pc") bits += if (mk.sub == "ip") s(R.string.map_pc_rough) else s(R.string.map_pc)
                else if (mk.sub.isNotBlank()) bits += mk.sub
                if (mk.me) bits += if (until() > System.currentTimeMillis()) s(R.string.map_sharing_short) else s(R.string.map_not_sharing)
                people.addView(ui.row(12) {
                    setPadding(ui.dp(16), ui.dp(10), ui.dp(8), ui.dp(10))
                    addView(View(activity).apply { background = ui.rounded(mk.color, 9) }, LinearLayout.LayoutParams(ui.dp(18), ui.dp(18)))
                    addView(ui.column(gap = 1) {
                        addView(ui.text(if (mk.me) s(R.string.map_you) else mk.name, 15f, bold = true, maxLines = 1))
                        addView(ui.muted(bits.joinToString(" · "), 12.5f, maxLines = 1))
                    }, LinearLayout.LayoutParams(0, WRAP, 1f))
                    addView(ui.iconButton("map-pin", s(R.string.map_center), ui.pal.text, 18) { map.centerOn(mk.lat, mk.lon, 16.0) })
                    if (!mk.me) addView(ui.iconButton("navigation", s(R.string.map_directions), ui.pal.accent, 18) {
                        activity.startActivityOrToast(Intent(Intent.ACTION_VIEW, android.net.Uri.parse("https://www.google.com/maps/dir/?api=1&destination=${mk.lat},${mk.lon}")))
                    })
                    isClickable = true; background = ui.ripple(null, 12); setOnClickListener { map.centerOn(mk.lat, mk.lon, 16.0) }
                })
            }
        }
        map.onMarkerTap = { mk -> map.centerOn(mk.lat, mk.lon, 16.0); note.text = listOf(if (mk.me) s(R.string.map_you) else mk.name, mk.sub).filter { it.isNotBlank() }.joinToString(" · ") }

        poll?.cancel()
        poll = viewScope.launch {
            var first = true
            while (isActive) {
                // the first fix is a fresh GPS reading (an old cached network fix can be far off); later ones may reuse a recent one
                if (app.extras.locationPermitted()) me = app.extras.location(fresh = first).first ?: me
                first = false
                if (settings.get(Keys.LOCATION_GROUP).isNotBlank()) {
                    val (ms, why) = app.extras.groupMembers(settings.get(Keys.LOCATION_GROUP))
                    members = ms
                    if (ms.isEmpty() && why.isNotBlank()) note.text = if (Regex("(?i)connect|timeout|unreachable|failed to|refused|resolve").containsMatchIn(why))
                        s(R.string.map_no_server) else why
                }
                if (app.link.connected() && System.currentTimeMillis() - lastPc > 120_000) { lastPc = System.currentTimeMillis(); pc = app.extras.pcLocation().first ?: pc }
                render()
                fillShare()
                delay(10_000)
            }
        }
    }

    private fun refreshNow() { host.rebuild() }

    override fun onHidden() { poll?.cancel(); poll = null }
}
