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
            if (st.connected) quickActions(c)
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

        // ---- settings
        c.group(s(R.string.link_settings_section)) {
            flag(s(R.string.link_enabled), s(R.string.link_enabled_sub), Keys.LINK_ENABLED, true) { on -> if (on) LinkService.startIfPaired(activity) else LinkService.stop(activity) }
            flag(s(R.string.link_direct), s(R.string.link_direct_sub), Keys.LINK_DIRECT, true) { app.link.kickNow() }
            textRow(s(R.string.link_relay), Keys.LINK_RELAY_URL, "wss://relay.example.com/ws", s(R.string.link_relay_sub), { relayError(it) }) { app.link.kickNow() }
            secretRow(s(R.string.link_relay_token), Keys.LINK_RELAY_TOKEN, "RELAY_TOKEN") { app.link.kickNow() }
            textRow(s(R.string.link_manual), Keys.LINK_MANUAL_ADDRESS, "192.168.1.20", s(R.string.link_manual_sub)) { app.link.kickNow() }
            textRow(s(R.string.link_device_name), Keys.LINK_DEVICE_NAME, android.os.Build.MODEL ?: "Phone")
        }
        st.relays.firstOrNull()?.let { r ->
            if (settings.get(Keys.LINK_RELAY_URL).isBlank()) c.addView(ui.banner(s(R.string.link_relay_found, r), ui.pal.accent, "info", "Use" to { settings.set(Keys.LINK_RELAY_URL, r); app.link.kickNow(); host.rebuild() }))
        }
        c.group(s(R.string.link_sharing_section)) {
            flag(s(R.string.link_handoff), s(R.string.link_handoff_sub), Keys.LINK_HANDOFF, true)
            flag(s(R.string.link_clip_to_pc), s(R.string.link_clip_to_pc_sub), Keys.LINK_CLIPBOARD_TO_PC, true)
            flag(s(R.string.link_mirror), s(R.string.link_mirror_sub), Keys.LINK_MIRROR_NOTIFICATIONS, false)
            flag(s(R.string.link_accept_files), s(R.string.link_accept_files_sub), Keys.LINK_ACCEPT_FILES, true)
        }
    }

    private fun relayError(v: String): String? {
        val t = v.trim()
        if (t.isEmpty()) return null
        return if ((t.startsWith("wss://") || t.startsWith("ws://")) && t.length > 8) null else s(R.string.link_url_bad)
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
            fun chip(label: String, icon: String, go: () -> Unit) = grid.addView(ui.button(label, Ui.Kind.GHOST, icon) { go() })
            chip(s(R.string.link_act_clip), "clipboard") {
                activity.startActivity(Intent(activity, com.jarvis.assistant.link.ShareToPcActivity::class.java).setAction(com.jarvis.assistant.link.ShareToPcActivity.ACTION_SEND_CLIPBOARD))
            }
            chip(s(R.string.link_act_file), "upload") { pickAndSend(result) }
            chip(s(R.string.link_act_play), "play") { tool("media", mapOf("action" to "toggle")) }
            chip(s(R.string.link_act_vol_down), "volume-1") { tool("system", mapOf("action" to "volume_down")) }
            chip(s(R.string.link_act_vol_up), "volume-2") { tool("system", mapOf("action" to "volume_up")) }
            chip(s(R.string.link_act_shot), "camera") { tool("system", mapOf("action" to "screenshot")) }
            chip(s(R.string.link_act_lock), "lock") { tool("system", mapOf("action" to "lock")) }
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
