package com.jarvis.assistant.ui.link

import android.content.Intent
import android.provider.OpenableColumns
import android.text.InputType
import android.widget.EditText
import android.widget.LinearLayout
import com.jarvis.assistant.R
import com.jarvis.assistant.link.LinkService
import com.jarvis.assistant.ui.kit.Dialogs
import com.jarvis.assistant.ui.kit.MATCH
import com.jarvis.assistant.ui.kit.Ui
import com.jarvis.assistant.ui.kit.WRAP
import com.jarvis.assistant.ui.kit.collectWhileAttached
import com.jarvis.assistant.ui.settings.SettingsPage
import com.jarvis.core.link.FoundPc
import com.jarvis.core.link.LinkStatus
import com.jarvis.core.settings.Keys
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/**
 * PC link: the connection to JARVIS on the PC (docs/LINK_PROTOCOL.md). Shows where the PC is (same Wi-Fi / relay), what it is doing, quick
 * actions on it, pairing with the PIN the PC shows, and every link setting. Mirrors the PC's "Phone" page.
 */
class LinkScreen : SettingsPage() {
    override val id = "link"
    override fun title() = s(R.string.link_title)

    private var found: List<FoundPc> = emptyList()
    private var searching = false
    private var busy = false
    private var pairAddress = ""
    /** The page is split into tabs (v1.1): one long scroll of every link tool was hard to use. */
    // v1.4.3: once the PC is connected, Status is the least needed tab - it moves to the end and Control opens first
    private val tabs: List<String> get() = tabsFor(app.link.status.value.connected)
    // resolved on first use: the screen has no host (so no app / link state) while it is being constructed
    private var pickedTab: String? = startTab?.also { startTab = null }
    private var tab: String
        get() = pickedTab ?: tabs.first().also { pickedTab = it }
        set(v) { pickedTab = v }

    /** v1.4.1: swipe left / right moves between the tabs. */
    override fun onSwipe(next: Boolean): Boolean {
        val t = tabs
        val i = t.indexOf(tab) + if (next) 1 else -1
        if (i !in t.indices) return false
        tab = t[i]; host.rebuild(); return true
    }

    companion object {
        val TABS = listOf("status", "control", "share", "server", "settings")
        fun tabsFor(connected: Boolean) = if (connected) TABS.drop(1) + "status" else TABS
        /** App icons sent by the PC, kept for the whole app session (they rarely change). */
        val winIcons = HashMap<String, android.graphics.Bitmap>()
        /** Open on this tab ("control", "share", …) - set by Home's one-tap buttons. */
        @JvmStatic var startTab: String? = null
    }

    override fun onShown() { app.link.kickNow(); if (app.linkStore.peers().isEmpty()) discover() }

    private fun discover() {
        if (searching) return
        searching = true
        host.rebuild()
        viewScope.launch {
            found = try { app.link.discover(1800) } catch (e: Exception) { emptyList() }
            searching = false
            if (pairAddress.isBlank()) found.firstOrNull()?.let { pairAddress = it.address }
            host.rebuild()
        }
    }

    private fun stateLine(st: LinkStatus): String {
        val peers = app.linkStore.peers()
        val name = peers.firstOrNull()?.name ?: "PC"
        return when {
            !settings.flag(Keys.LINK_ENABLED, true) -> s(R.string.link_state_off)
            peers.isEmpty() -> s(R.string.link_state_unpaired)
            st.pc != null -> s(R.string.link_state_connected, st.pc!!.peer.name, s(if (st.pc!!.route == "lan") R.string.link_route_lan else R.string.link_route_relay))
            st.state == "waiting_relay" -> s(R.string.link_state_waiting, name)
            st.state == "searching" || st.state == "connecting" -> s(R.string.link_state_searching, name)
            else -> s(R.string.link_state_offline, name)
        }
    }

    override fun fill(c: LinearLayout) {
        val st = app.link.status.value
        val peers = app.linkStore.peers()

        // ---- status card (live)
        val statusText = ui.text(stateLine(st), 16f, bold = true)
        val detail = ui.muted(st.lastError, 13f)
        val dot = ui.icon("smartphone", 26, if (st.connected) ui.pal.ok else ui.pal.muted)
        val card = ui.card {
            addView(ui.row(12) {
                addView(dot)
                addView(ui.column(gap = 2) { addView(statusText); addView(detail) }, LinearLayout.LayoutParams(0, WRAP, 1f))
                if (peers.isNotEmpty() && !st.connected) addView(ui.button(s(R.string.link_retry), Ui.Kind.GHOST) { app.link.kickNow(); LinkService.startIfPaired(activity) })
            })
        }
        c.addView(card)
        card.collectWhileAttached(app.link.status) { now ->
            statusText.text = stateLine(now)
            detail.text = presenceLine(now).ifEmpty { now.lastError }
            dot.setColorFilter(if (now.connected) ui.pal.ok else ui.pal.muted)
        }

        // ---- tabs
        val tabs = this.tabs.map { it to s(when (it) { "status" -> R.string.link_tab_status; "control" -> R.string.link_tab_control; "share" -> R.string.link_tab_share
            "server" -> R.string.link_tab_server; else -> R.string.link_tab_settings }) }
        val strip = ui.row(8) { setPadding(0, ui.dp(10), 0, ui.dp(4)) }
        tabs.forEach { (k, label) -> strip.addView(ui.chip(label, tab == k) { if (tab != k) { tab = k; host.rebuild() } }) }
        val hs = ui.hscroll(strip)
        c.addView(hs)
        // keep the selected tab in view (the strip is wider than the screen)
        hs.post { strip.getChildAt(this.tabs.indexOf(tab)).let { v -> if (v != null) hs.smoothScrollTo((v.left - ui.dp(24)).coerceAtLeast(0), 0) } }
        when (tab) {
            "control" -> { controlTab(c, st); return }
            "share" -> { shareTab(c); return }
            "server" -> { serverTab(c); return }
            "settings" -> { settingsTab(c, st); return }
        }

        // ---- diagnostics
        if (peers.isNotEmpty()) {
            val diag = ui.column(gap = 4)
            c.addView(ui.card {
                addView(ui.button(s(R.string.link_test), Ui.Kind.GHOST, "activity") {
                    diag.removeAllViews(); diag.addView(ui.muted("…", 13f))
                    viewScope.launch {
                        val steps = app.link.diagnose()
                        diag.removeAllViews()
                        steps.forEach { (ok, text) -> diag.addView(ui.row(8) {
                            addView(ui.icon(if (ok) "check-circle" else "alert-triangle", 16, if (ok) ui.pal.ok else ui.pal.warn))
                            addView(ui.text(text, 13.5f), LinearLayout.LayoutParams(0, WRAP, 1f))
                        }) }
                    }
                })
                addView(diag)
                ui.hint(this, s(R.string.link_background_hint), diag)
                addView(ui.button(s(R.string.perm_restricted_open), Ui.Kind.TEXT) { try { activity.startActivity(app.permissions.appDetailsIntent()) } catch (e: Exception) { } })
            })
        }

        // ---- the paired PC
        peers.firstOrNull()?.let { pc ->
            c.group(s(R.string.link_pc_section)) {
                flag(s(R.string.link_allow_control, pc.name), s(R.string.link_allow_control_sub), "LinkAllow_${pc.id}", pc.allowControl) { on -> app.linkStore.updatePeer(pc.id, allowControl = on) }
                link(s(R.string.link_unpair, pc.name), null, "x-circle") {
                    Dialogs.confirm(activity, ui, s(R.string.link_unpair, pc.name), s(R.string.link_unpair_confirm, pc.name), s(R.string.link_unpair, pc.name), danger = true) {
                        app.link.unpair(pc.id)
                        if (app.linkStore.peers().isEmpty()) LinkService.stop(activity)
                        host.rebuild()
                    }
                }
            }
        }

        // ---- pairing
        c.addView(ui.sectionHeader(s(R.string.link_pair_section)))
        c.addView(ui.card {
            addView(ui.muted(s(R.string.link_pair_how), 13.5f))
            if (searching) addView(ui.muted(s(R.string.link_finding), 13f))
            else if (found.isEmpty()) addView(ui.button(s(R.string.link_find), Ui.Kind.GHOST, "search") { discover() })
            for (pc in found) {
                addView(ui.settingRow(pc.name, pc.address + if (pc.pairing) " · " + s(R.string.link_found_pairing) else "", null, "monitor", chevron = false) {
                    pairAddress = pc.address; host.rebuild()
                })
            }
            val addr = ui.field(s(R.string.link_address_hint), pairAddress) { pairAddress = it }
            addView(ui.muted(s(R.string.link_address), 12.5f)); addView(addr)
            val pin: EditText = ui.field(s(R.string.link_pin_hint), "").apply { inputType = InputType.TYPE_CLASS_NUMBER }
            addView(ui.muted(s(R.string.link_pin), 12.5f)); addView(pin)
            addView(ui.button(if (busy) s(R.string.link_pairing) else s(R.string.link_pair_button), Ui.Kind.PRIMARY, "link") {
                if (busy) return@button
                busy = true; host.rebuild()
                viewScope.launch {
                    val r = app.link.pair(pairAddress.ifBlank { addr.text.toString() }, pin.text.toString())
                    busy = false
                    if (r.ok) { settings.setFlag(Keys.LINK_ENABLED, true); LinkService.startIfPaired(activity) }
                    Dialogs.message(activity, ui, s(R.string.link_title), r.text)
                    host.rebuild()
                }
            })
        })

    }

    // ================================================================================================ tabs
    private fun controlTab(c: LinearLayout, st: LinkStatus) {
        if (app.linkStore.peers().isEmpty()) { c.addView(ui.emptyState("link", s(R.string.link_state_unpaired), s(R.string.link_pair_how))); return }
        c.addView(com.jarvis.assistant.link.Transfers.card(ui, app.link))
        if (st.connected) quickActions(c) else c.addView(ui.card { addView(ui.muted(s(R.string.link_control_offline), 13.5f)) })
        if (st.connected) windowsCard(c)
        bandoorCard(c)
    }

    /**
     * v1.4 "Windows on your PC": every open window with its display; bring to front, minimise, maximise, snap left / right, move to the next
     * display, close. Closing needs the fingerprint (or the phone's PIN) and asks the app to close - like its X button - so an app with unsaved
     * work asks to save on the PC instead of losing it. Protected windows (terminals, JARVIS, Windows system) have no close button.
     */
    private fun windowsCard(c: LinearLayout) {
        // v1.4.1 layout: app icon + name, the window title, then one quiet row of actions; tap the card to bring it to the front.
        val status = ui.muted(s(R.string.win_loading), 13f)
        val refresh = ui.iconButton("refresh_cw", s(R.string.win_refresh), ui.pal.muted, 18) {}
        c.addView(ui.row(8) {
            addView(ui.sectionHeader(s(R.string.win_section)), LinearLayout.LayoutParams(0, WRAP, 1f))
            addView(refresh)
        })
        c.addView(status)
        val list = ui.column(gap = 8)
        c.addView(list)
        var displays = 1

        fun appIcon(key: String, name: String): android.view.View {
            val bmp = winIcons[key]
            val box = android.widget.FrameLayout(activity).apply {
                background = ui.rounded(com.jarvis.assistant.ui.kit.Themes.withAlpha(ui.pal.accent, 26), 12)
                layoutParams = LinearLayout.LayoutParams(ui.dp(42), ui.dp(42))
            }
            if (bmp != null) box.addView(android.widget.ImageView(activity).apply { setImageBitmap(bmp); scaleType = android.widget.ImageView.ScaleType.FIT_CENTER },
                android.widget.FrameLayout.LayoutParams(ui.dp(28), ui.dp(28), android.view.Gravity.CENTER))
            else box.addView(ui.text(name.take(1).uppercase().ifBlank { "?" }, 17f, ui.pal.accent, bold = true).apply { gravity = android.view.Gravity.CENTER },
                android.widget.FrameLayout.LayoutParams(MATCH, MATCH))
            return box
        }

        fun load() {
            status.text = s(R.string.win_loading)
            viewScope.launch {
                val r = app.link.toolOnPc("pc_windows", mapOf("action" to "list", "icons" to true))
                list.removeAllViews()
                if (!r.ok) { status.text = r.text.ifBlank { s(R.string.win_failed) }; return@launch }
                @Suppress("UNCHECKED_CAST")
                (r.data["icons"] as? Map<String, Any?>)?.forEach { (k, v) ->
                    if (!winIcons.containsKey(k)) try {
                        val bytes = android.util.Base64.decode(v.toString(), android.util.Base64.DEFAULT)
                        android.graphics.BitmapFactory.decodeByteArray(bytes, 0, bytes.size)?.let { winIcons[k] = it }
                    } catch (_: Exception) { }
                }
                @Suppress("UNCHECKED_CAST")
                val wins = (r.data["windows"] as? List<Map<String, Any?>>).orEmpty()
                displays = (r.data["displays"] as? List<*>)?.size ?: 1
                status.text = r.text
                var lastDisp = -1
                for (w in wins.sortedBy { (it["display"] as? Number)?.toInt() ?: 1 }) {
                    val id = (w["id"] as? Number)?.toLong() ?: continue
                    val title = w["title"]?.toString().orEmpty()
                    val name = (w["name"] ?: w["app"])?.toString().orEmpty()
                    val disp = (w["display"] as? Number)?.toInt() ?: 1
                    if (displays > 1 && disp != lastDisp) { lastDisp = disp; list.addView(ui.muted(s(R.string.win_display, disp).uppercase(), 11.5f).apply { setPadding(ui.dp(6), ui.dp(6), 0, 0) }) }
                    val state = listOfNotNull(if (w["minimized"] == true) s(R.string.win_minimized) else if (w["maximized"] == true) s(R.string.win_maximized) else null,
                        if (w["active"] == true) s(R.string.win_active) else null).joinToString(" · ")
                    val line = ui.muted(state, 12f, maxLines = 1)
                    fun act(action: String, extra: Map<String, Any?> = emptyMap()) {
                        line.text = "…"
                        viewScope.launch { val res = app.link.toolOnPc("pc_windows", mapOf("action" to action, "id" to id, "icons" to false) + extra); line.text = res.text; if (res.ok && action != "focus") load() }
                    }
                    val bar = ui.row(0) {
                        background = ui.rounded(ui.pal.panel2, 14)
                        setPadding(ui.dp(2), 0, ui.dp(2), 0)
                    }
                    fun b(icon: String, label: String, tint: Int = ui.pal.text, go: () -> Unit) =
                        bar.addView(ui.iconButton(icon, label, tint, 18) { go() }, LinearLayout.LayoutParams(0, ui.dp(44), 1f))
                    b("minus", s(R.string.win_min)) { act("minimize") }
                    b(if (w["maximized"] == true) "minimize_2" else "maximize_2", s(R.string.win_max)) { act(if (w["maximized"] == true) "restore" else "maximize") }
                    b("arrow_left", s(R.string.win_snap_left)) { act("snap", mapOf("where" to "left")) }
                    b("arrow_right", s(R.string.win_snap_right)) { act("snap", mapOf("where" to "right")) }
                    if (displays > 1) b("columns", s(R.string.win_move)) { act("move", mapOf("display" to (disp % displays) + 1)) }
                    fun closeIt() = com.jarvis.assistant.platform.Biometric.confirm(activity, s(R.string.win_close_title), title.take(60)) { ok, why ->
                        if (ok) act("close") else line.text = why
                    }
                    if (w["protected"] != true) b("x", s(R.string.win_close), ui.pal.err) { closeIt() }
                    // v1.4.3: every other option for this window in a bottom sheet (the ⋯ button, or long-press the card)
                    fun more() = windowSheet(name.ifBlank { s(R.string.win_untitled) }, title, w, disp, displays, { a, x -> act(a, x) }, { closeIt() })
                    b("more_horizontal", s(R.string.win_more)) { more() }
                    val card = ui.card(padH = 14, padV = 12, gap = 10) {
                        addView(ui.row(12) {
                            addView(appIcon(w["icon"]?.toString().orEmpty(), name))
                            addView(ui.column(gap = 1) {
                                addView(ui.text(name.ifBlank { s(R.string.win_untitled) }, 15f, bold = true, maxLines = 1))
                                addView(ui.muted(title.ifBlank { s(R.string.win_untitled) }, 12.5f, maxLines = 1).apply { ellipsize = android.text.TextUtils.TruncateAt.END })
                                if (state.isNotEmpty()) addView(line)
                            }, LinearLayout.LayoutParams(0, WRAP, 1f))
                            if (w["active"] == true) addView(android.view.View(activity).apply { background = ui.rounded(ui.pal.ok, 5) }, LinearLayout.LayoutParams(ui.dp(9), ui.dp(9)))
                        })
                        addView(bar, LinearLayout.LayoutParams(MATCH, WRAP))
                    }
                    card.isClickable = true
                    card.setOnClickListener { act("focus") }
                    card.setOnLongClickListener { more(); true }
                    card.contentDescription = "$name: $title"
                    list.addView(card)
                }
                if (wins.isEmpty()) list.addView(ui.muted(s(R.string.win_none), 13f))
            }
        }
        refresh.setOnClickListener { load() }
        load()
    }

    /** v1.4.3: the options sheet for one window on the PC. */
    private fun windowSheet(name: String, title: String, w: Map<String, Any?>, disp: Int, displays: Int,
                            act: (String, Map<String, Any?>) -> Unit, close: () -> Unit) {
        Dialogs.sheet(activity, ui) { box, dismiss ->
            box.addView(ui.text(name, 18f, bold = true, maxLines = 1))
            box.addView(ui.muted(title, 13f, maxLines = 2))
            fun item(icon: String, label: String, tint: Int = ui.pal.accent, go: () -> Unit) = box.addView(ui.row(14) {
                setPadding(ui.dp(6), ui.dp(11), ui.dp(6), ui.dp(11)); isClickable = true; isFocusable = true; background = ui.ripple(null, 14)
                addView(ui.icon(icon, 22, tint))
                addView(ui.text(label, 15.5f, if (tint == ui.pal.err) ui.pal.err else ui.pal.text), LinearLayout.LayoutParams(0, WRAP, 1f))
                setOnClickListener { dismiss(); go() }
            })
            fun go(a: String, x: Map<String, Any?> = emptyMap()) = act(a, x)
            item("monitor", s(R.string.win_focus)) { go("focus") }
            item("minus", s(R.string.win_min)) { go("minimize") }
            if (w["maximized"] == true) item("minimize_2", s(R.string.win_restore)) { go("restore") } else item("maximize_2", s(R.string.win_max)) { go("maximize") }
            box.addView(ui.muted(s(R.string.win_snap_to).uppercase(), 11.5f).apply { setPadding(ui.dp(6), ui.dp(8), 0, 0) })
            val grid = com.jarvis.assistant.ui.kit.FlowLayout(activity, ui.dp(8))
            for ((k, label) in listOf("left" to R.string.win_p_left, "right" to R.string.win_p_right, "top" to R.string.win_p_top, "bottom" to R.string.win_p_bottom,
                    "top-left" to R.string.win_p_tl, "top-right" to R.string.win_p_tr, "bottom-left" to R.string.win_p_bl, "bottom-right" to R.string.win_p_br,
                    "center" to R.string.win_p_center))
                grid.addView(ui.chip(s(label), false) { dismiss(); go("snap", mapOf("where" to k)) })
            box.addView(grid, LinearLayout.LayoutParams(MATCH, WRAP))
            item("layers", s(R.string.win_float)) { go("float", mapOf("on" to true)) }
            item("square", s(R.string.win_unfloat)) { go("float", mapOf("on" to false)) }
            if (displays > 1) for (d in 1..displays) if (d != disp) item("columns", s(R.string.win_move_to, d)) { go("move", mapOf("display" to d)) }
            if (w["protected"] != true) item("x", s(R.string.win_close), ui.pal.err) { close() }
            else box.addView(ui.muted(s(R.string.win_protected), 12.5f))
        }
    }

    /** Barndoor protocol: seal the PC behind its full-screen lock, or open it again. */
    private fun bandoorCard(c: LinearLayout) {
        c.addView(ui.sectionHeader(s(R.string.band_section)))
        val stateText = ui.text("", 16f, bold = true)
        val sub = ui.muted("", 13f)
        val badge = ui.iconBadge("shield", ui.pal.accent, 40)
        val lockBtn = ui.button(s(R.string.band_lock), Ui.Kind.DANGER, "lock") {}
        val openBtn = ui.button(s(R.string.band_unlock), Ui.Kind.PRIMARY, "unlock") {}
        val card = ui.card {
            addView(ui.row(12) {
                addView(badge)
                addView(ui.column(gap = 2) { addView(stateText); addView(sub) }, LinearLayout.LayoutParams(0, WRAP, 1f))
            })
            ui.hint(this, s(R.string.band_about), badge)
            addView(ui.row(10) { addView(lockBtn, LinearLayout.LayoutParams(0, WRAP, 1f)); addView(openBtn, LinearLayout.LayoutParams(0, WRAP, 1f)) })
        }
        fun act(action: String) {
            val go = {
                viewScope.launch {
                    sub.text = "…"
                    val r = app.link.bandoor(action)
                    sub.text = r.text
                }
            }
            if (action == "lock") Dialogs.confirm(activity, ui, s(R.string.band_lock), s(R.string.band_lock_confirm, app.link.pcName()), s(R.string.band_lock), danger = true) { go() }
            else go()
        }
        lockBtn.setOnClickListener { act("lock") }
        openBtn.setOnClickListener { act("unlock") }
        c.addView(card)
        card.collectWhileAttached(app.link.bandoorState) { b ->
            stateText.text = if (b.locked) s(R.string.band_state_on) else s(R.string.band_state_off)
            stateText.setTextColor(if (b.locked) ui.pal.err else ui.pal.text)
            if (b.locked && b.sinceMs > 0) sub.text = s(R.string.band_since, java.text.DateFormat.getTimeInstance(java.text.DateFormat.SHORT).format(java.util.Date(b.sinceMs)), b.by.ifBlank { "JARVIS" })
            lockBtn.visibility = if (b.locked) android.view.View.GONE else android.view.View.VISIBLE
            openBtn.visibility = if (b.locked) android.view.View.VISIBLE else android.view.View.GONE
        }
        viewScope.launch { if (app.link.connected()) app.link.bandoor("status") }
    }

    private fun shareTab(c: LinearLayout) {
        c.addView(com.jarvis.assistant.link.Transfers.card(ui, app.link))
        // ---- Walls with Ear
        c.group(s(R.string.ear_section), s(R.string.ear_section_sub)) {
            segmented(s(R.string.ear_policy), Keys.EAR_ALLOW, listOf("ask" to s(R.string.ear_policy_ask), "allow" to s(R.string.ear_policy_allow), "off" to s(R.string.ui_off)), "ask", s(R.string.ear_policy_sub))
            val listening = com.jarvis.assistant.link.Ear.sinkSid.isNotEmpty()
            link(if (listening) s(R.string.ear_stop_listen) else s(R.string.ear_listen_pc), s(R.string.ear_listen_pc_sub), "radio") {
                viewScope.launch {
                    val r = app.extras.ear(if (listening) "stop" else "listen")
                    Dialogs.message(activity, ui, s(R.string.ear_section), r.message)
                    host.rebuild()
                }
            }
            link(s(R.string.ear_let_pc), s(R.string.ear_let_pc_sub), "mic") {
                viewScope.launch { val r = app.extras.ear("stream"); Dialogs.message(activity, ui, s(R.string.ear_section), r.message) }
            }
        }

        // ---- live location
        c.group(s(R.string.loc_section), s(R.string.loc_section_sub)) {
            link(s(R.string.map_open), s(R.string.map_open_sub), "map-pin") { com.jarvis.assistant.ui.Screens.create("live_map")?.let { host.push(it) } }
            if (!app.extras.locationPermitted()) link(s(R.string.loc_permission), s(R.string.loc_permission_sub), "map-pin") {
                activity.requestPermissions(arrayOf(android.Manifest.permission.ACCESS_FINE_LOCATION, android.Manifest.permission.ACCESS_COARSE_LOCATION), 7301)
            }
            textRow(s(R.string.loc_code), Keys.LOCATION_GROUP, "7KQ4-M2XP-9RTA", s(R.string.loc_code_sub))
            val sharing = (settings.get(Keys.LOCATION_SHARE_UNTIL).toLongOrNull() ?: 0L) > System.currentTimeMillis()
            link(if (sharing) s(R.string.loc_stop_sharing) else s(R.string.loc_share_hour), null, "navigation") {
                viewScope.launch {
                    val r = if (sharing) app.extras.stopSharing() else app.extras.shareLocation(60, settings.get(Keys.LOCATION_GROUP))
                    Dialogs.message(activity, ui, s(R.string.loc_section), r.message); host.rebuild()
                }
            }
            link(s(R.string.loc_members), null, "users") {
                viewScope.launch {
                    val (ms, why) = app.extras.groupMembers(settings.get(Keys.LOCATION_GROUP))
                    if (ms.isEmpty()) Dialogs.message(activity, ui, s(R.string.loc_section), why)
                    else Dialogs.show(activity, ui) { cc, dismiss ->
                        cc.addView(ui.title(s(R.string.loc_members), 19f))
                        ms.forEach { m ->
                            val lat = m["lat"] as Double; val lon = m["lon"] as Double
                            cc.addView(ui.button("${m["name"]}${if (m["me"] == true) " (you)" else ""}", Ui.Kind.GHOST, "map-pin") {
                                activity.startActivityOrToast(Intent(Intent.ACTION_VIEW, android.net.Uri.parse(com.jarvis.core.link.LocationGroups.mapsLink(lat, lon, "${m["name"]}"))))
                            })
                        }
                        cc.addView(ui.button(s(R.string.ui_dismiss), Ui.Kind.PRIMARY) { dismiss() })
                    }
                }
            }
        }

    }

    private fun serverTab(c: LinearLayout) {
        // ---- JARVIS Server: where it is, whether it answers, and the reports queued for it
        val base = com.jarvis.assistant.data.ServerSync.serverBase(app)
        val line = ui.muted(if (base.isEmpty()) s(R.string.server_none) else base, 13.5f)
        val result = ui.muted("", 13f)
        c.addView(ui.sectionHeader(s(R.string.server_section)))
        c.addView(ui.card {
            addView(ui.row(12) {
                addView(ui.iconBadge("database", if (base.isEmpty()) ui.pal.warn else ui.pal.ok, 40))
                addView(ui.column(gap = 2) { addView(ui.text(s(R.string.server_title), 16f, bold = true)); addView(line) }, LinearLayout.LayoutParams(0, WRAP, 1f))
            })
            // v1.4.1: what the server said last (check-in time, announcement, newer version) - refreshed when this tab opens
            val sync = com.jarvis.assistant.data.ServerSync
            val live = ui.text("", 13.5f)
            fun liveText(): String {
                val bits = ArrayList<String>()
                bits += when {
                    base.isEmpty() -> s(R.string.server_none)
                    sync.lastHelloAt == 0L -> s(R.string.server_never)
                    sync.lastHelloOk == true -> s(R.string.server_last_ok, android.text.format.DateUtils.getRelativeTimeSpanString(sync.lastHelloAt).toString())
                    else -> s(R.string.server_last_bad, sync.lastError.ifBlank { "?" })
                }
                if (sync.latestVersion.isNotBlank()) bits += s(R.string.server_update, sync.latestVersion)
                if (sync.announcement.isNotBlank()) bits += "📣 " + sync.announcement
                return bits.joinToString("\n")
            }
            live.text = liveText()
            addView(live)
            if (base.isNotEmpty()) viewScope.launch {
                withContext(Dispatchers.IO) { try { sync.hello(activity, app) } catch (_: Exception) { false } }
                live.text = liveText()
            }
            ui.hint(this, s(R.string.server_about), this)
            addView(ui.row(10) {
                addView(ui.button(s(R.string.server_test), Ui.Kind.GHOST, "activity") {
                    result.text = "…"
                    viewScope.launch {
                        // v1.3: every step in plain words (address, reachability, server version, token, check-in) instead of one yes/no
                        val steps = withContext(Dispatchers.IO) { com.jarvis.assistant.data.ServerSync.test(activity, app) }
                        result.text = steps.joinToString("\n") { (ok, t) -> (if (ok) "✓ " else "✗ ") + t } +
                            (if (steps.all { it.first }) "\n" + s(R.string.server_ok) else "")
                    }
                }, LinearLayout.LayoutParams(0, WRAP, 1f))
                addView(ui.button(s(R.string.server_send_now, com.jarvis.assistant.data.CrashReporter.pendingCount(activity)), Ui.Kind.GHOST, "upload") {
                    result.text = "…"
                    viewScope.launch {
                        withContext(Dispatchers.IO) { com.jarvis.assistant.data.ServerSync.tick(activity, app) }
                        result.text = s(R.string.server_sent_left, com.jarvis.assistant.data.CrashReporter.pendingCount(activity))
                    }
                }, LinearLayout.LayoutParams(0, WRAP, 1f))
            })
            addView(result)
        })
        c.group(s(R.string.link_relay)) {
            flag(s(R.string.server_use_pc), s(R.string.server_use_pc_sub), com.jarvis.assistant.data.ServerSync.USE_PC_SERVER, true)
            textRow(s(R.string.link_relay), Keys.LINK_RELAY_URL, com.jarvis.assistant.BuildConfig.JARVIS_SERVER_URL.ifBlank { "https://jarvis.example.com" }, s(R.string.link_relay_sub), { relayError(it) }) {
                com.jarvis.assistant.data.ServerSync.normalizeStored(app)
                app.link.kickNow(); com.jarvis.assistant.data.ServerSync.syncNow(); host.rebuild()
            }
            secretRow(s(R.string.link_relay_token), Keys.LINK_RELAY_TOKEN, "RELAY_TOKEN") { app.link.kickNow() }
            secretRow(s(R.string.server_report_token), "CrashReportToken", "REPORT_TOKEN") { com.jarvis.assistant.data.ServerSync.syncNow() }
        }
        // ---- crash reports
        c.group(s(R.string.crash_section), s(R.string.crash_section_sub)) {
            flag(s(R.string.crash_send), s(R.string.crash_send_sub), Keys.CRASH_REPORTS, true)
            link(s(R.string.crash_report_problem), s(R.string.crash_report_problem_sub), "alert") {
                val field = EditText(activity).apply { hint = s(R.string.crash_report_hint); minLines = 3 }
                Dialogs.show(activity, ui) { cc, dismiss ->
                    cc.addView(ui.title(s(R.string.crash_report_problem), 19f))
                    cc.addView(field)
                    cc.addView(ui.button(s(R.string.crash_send_now), Ui.Kind.PRIMARY) {
                        val note = field.text.toString().trim()
                        dismiss()
                        if (note.isEmpty()) return@button
                        com.jarvis.assistant.data.CrashReporter.queue(activity, "issue", note.lines().first().take(120), logs = com.jarvis.core.util.LogRedactor.redact(app.appLog.readTail(16 * 1024), 16_000), note = note)
                        viewScope.launch {
                            val n = withContext(Dispatchers.IO) { com.jarvis.assistant.data.CrashReporter.upload(activity, app.http, app.serverUrl(), app.reportToken(), true) }
                            Dialogs.message(activity, ui, s(R.string.crash_report_problem), if (n > 0) s(R.string.crash_sent) else s(R.string.crash_queued))
                        }
                    })
                }
            }
        }

    }

    private fun settingsTab(c: LinearLayout, st: LinkStatus) {
        // ---- settings
        c.group(s(R.string.link_settings_section)) {
            flag(s(R.string.link_enabled), s(R.string.link_enabled_sub), Keys.LINK_ENABLED, true) { on -> if (on) LinkService.startIfPaired(activity) else LinkService.stop(activity) }
            flag(s(R.string.link_direct), s(R.string.link_direct_sub), Keys.LINK_DIRECT, true) { app.link.kickNow() }
            textRow(s(R.string.link_manual), Keys.LINK_MANUAL_ADDRESS, "192.168.1.20", s(R.string.link_manual_sub)) { app.link.kickNow() }
            textRow(s(R.string.link_device_name), Keys.LINK_DEVICE_NAME, android.os.Build.MODEL ?: "Phone")
        }
        st.relays.firstOrNull()?.let { r ->
            if (settings.get(Keys.LINK_RELAY_URL).isBlank()) c.addView(ui.banner(s(R.string.link_relay_found, r), ui.pal.accent, "info", "Use" to { settings.set(Keys.LINK_RELAY_URL, com.jarvis.core.net.ServerUrl.httpBase(r).ifEmpty { r }); app.link.kickNow(); host.rebuild() }))
        }
        c.group(s(R.string.link_sharing_section)) {
            flag(s(R.string.link_handoff), s(R.string.link_handoff_sub), Keys.LINK_HANDOFF, true)
            flag(s(R.string.link_clip_to_pc), s(R.string.link_clip_to_pc_sub), Keys.LINK_CLIPBOARD_TO_PC, true)
            flag(s(R.string.link_mirror), s(R.string.link_mirror_sub), Keys.LINK_MIRROR_NOTIFICATIONS, false)
            flag(s(R.string.link_accept_files), s(R.string.link_accept_files_sub), Keys.LINK_ACCEPT_FILES, true)
        }
        c.group(s(R.string.link_continuity_section)) {
            // v1.4.6: Bluetooth "Nearby" (walk-away lock on the PC) and "Anywhere" (the PC over Tailscale, away from home)
            flag(s(R.string.link_nearby), s(R.string.link_nearby_sub, com.jarvis.assistant.link.BleNearby.status), com.jarvis.assistant.link.BleNearby.KEY, false) { on ->
                if (on && !com.jarvis.assistant.link.BleNearby.permitted(activity) && android.os.Build.VERSION.SDK_INT >= 31)
                    activity.requestPermissions(arrayOf(android.Manifest.permission.BLUETOOTH_ADVERTISE), 7311)
                com.jarvis.assistant.link.BleNearby.start(activity.applicationContext, app)
            }
            val anywhere = settings.get("LinkPcAnywhere")
            flag(s(R.string.link_anywhere), if (anywhere.isBlank()) s(R.string.link_anywhere_none) else s(R.string.link_anywhere_sub, anywhere), "LinkAnywhere", true) { app.link.kickNow() }
        }
    }

    private fun relayError(v: String): String? {
        val t = v.trim()
        if (t.isEmpty()) return null
        return com.jarvis.assistant.data.ServerSync.problemWith(t)          // any spelling; plain http/ws only for addresses on your own network
    }

    private fun presenceLine(st: LinkStatus): String {
        val p = st.pc?.presence ?: return ""
        val bits = ArrayList<String>()
        (p["battery"] as? Number)?.let { bits += s(R.string.link_pc_battery, it.toInt()) + if (p["charging"] == true) " ⚡" else "" }
        val cpu = (p["cpu"] as? Number)?.toInt()
        val ram = (p["ram"] as? Number)?.toInt()
        if (cpu != null && ram != null) bits += s(R.string.link_pc_cpu, cpu, ram)
        (p["playing"] as? String)?.takeIf { it.isNotBlank() }?.let { bits += s(R.string.link_pc_playing, it) }
        return bits.joinToString(" · ")
    }

    private fun quickActions(c: LinearLayout) {
        c.addView(ui.sectionHeader(s(R.string.link_quick_section)))
        val input = ui.field(s(R.string.link_run_hint), "", imeSend = true)
        val result = ui.muted("", 13f)
        fun run(text: String) {
            if (text.isBlank()) return
            result.text = "…"
            viewScope.launch { result.text = app.link.runOnPc(text, "text", 30_000).text }
        }
        fun tool(name: String, args: Map<String, Any?>) {
            result.text = "…"
            viewScope.launch { result.text = app.link.toolOnPc(name, args).text }
        }
        input.setOnEditorActionListener { _, _, _ -> run(input.text.toString()); input.setText(""); true }
        c.addView(ui.card {
            addView(ui.row(8) {
                addView(input, LinearLayout.LayoutParams(0, WRAP, 1f))
                addView(ui.iconButton("send", s(R.string.link_run)) { run(input.text.toString()); input.setText("") })
            })
            val grid = com.jarvis.assistant.ui.kit.FlowLayout(activity, ui.dp(8))
            // v1.4.3: long-press a button for its other options (bottom sheet)
            fun chip(label: String, icon: String, more: com.jarvis.assistant.link.PcMenus.Kind? = null, go: () -> Unit) =
                grid.addView(ui.button(label, Ui.Kind.GHOST, icon) { go() }.apply {
                    if (more != null) setOnLongClickListener { com.jarvis.assistant.link.PcMenus.open(activity, ui, app, viewScope, more) { pickAndSend(result) }; true }
                })
            chip(s(R.string.link_act_clip), "clipboard", com.jarvis.assistant.link.PcMenus.Kind.CLIPBOARD) {
                activity.startActivity(Intent(activity, com.jarvis.assistant.link.ShareToPcActivity::class.java).setAction(com.jarvis.assistant.link.ShareToPcActivity.ACTION_SEND_CLIPBOARD))
            }
            chip(s(R.string.link_act_file), "upload", com.jarvis.assistant.link.PcMenus.Kind.FILE) { pickAndSend(result) }
            chip(s(R.string.link_act_play), "play", com.jarvis.assistant.link.PcMenus.Kind.MEDIA) { tool("media", mapOf("action" to "toggle")) }
            chip(s(R.string.link_act_vol_down), "volume-1", com.jarvis.assistant.link.PcMenus.Kind.VOLUME) { tool("system", mapOf("action" to "volume_down")) }
            chip(s(R.string.link_act_vol_up), "volume-2", com.jarvis.assistant.link.PcMenus.Kind.VOLUME) { tool("system", mapOf("action" to "volume_up")) }
            chip(s(R.string.link_act_shot), "camera", com.jarvis.assistant.link.PcMenus.Kind.SCREENSHOT) { tool("system", mapOf("action" to "screenshot")) }
            chip(s(R.string.link_act_lock), "lock", com.jarvis.assistant.link.PcMenus.Kind.POWER) { tool("system", mapOf("action" to "lock")) }
            if (com.jarvis.assistant.ui.kit.Ui.showDescriptions) grid.addView(ui.muted(s(R.string.pcm_hint), 12f)) else grid.tooltipText = s(R.string.pcm_hint)
            addView(grid, LinearLayout.LayoutParams(MATCH, WRAP))
            addView(result)
        })
    }

    private fun pickAndSend(result: android.widget.TextView) {
        val pick = Intent(Intent.ACTION_OPEN_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE).setType("*/*")
        activity.launchForResult(pick) { code, data ->
            val uri = data?.data ?: return@launchForResult
            if (code != android.app.Activity.RESULT_OK) return@launchForResult
            val cr = activity.contentResolver
            viewScope.launch {
                result.text = "…"
                val (name, size) = withContext(Dispatchers.IO) {
                    var n = "file"; var sz = 0L
                    try { cr.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE), null, null, null)?.use { cur -> if (cur.moveToFirst()) { n = cur.getString(0) ?: n; sz = cur.getLong(1) } } } catch (e: Exception) { }
                    n to sz
                }
                result.text = app.link.sendFile(name, size, cr.getType(uri) ?: "application/octet-stream", { cr.openInputStream(uri) ?: throw java.io.IOException("can't read") }) { sent, total ->
                    result.post { result.text = "${sent * 100 / maxOf(total, 1)}%" }
                }.text
            }
        }
    }
}
