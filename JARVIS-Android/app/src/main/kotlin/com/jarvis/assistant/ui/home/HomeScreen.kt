package com.jarvis.assistant.ui.home

import android.view.Gravity
import android.view.View
import android.widget.FrameLayout
import android.widget.LinearLayout
import com.jarvis.assistant.R
import com.jarvis.assistant.ui.chat.ChatScreen
import com.jarvis.assistant.ui.kit.MATCH
import com.jarvis.assistant.ui.kit.OrbView
import com.jarvis.assistant.ui.kit.PageOpener
import com.jarvis.assistant.ui.kit.Screen
import com.jarvis.assistant.ui.kit.Ui
import com.jarvis.assistant.ui.kit.WRAP
import com.jarvis.assistant.ui.kit.collectWhileAttached
import com.jarvis.core.greeting.Greeting
import com.jarvis.core.link.LinkStatus
import com.jarvis.core.time.TimeParser
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.time.format.DateTimeFormatter

/**
 * Home: the phone version of the PC's dashboard. Greeting and the orb (tap to talk), the PC card (connection, its battery / CPU / music, one-tap
 * actions), what is left of today, what JARVIS remembers, and shortcuts to the rest of the app.
 */
class HomeScreen : Screen() {
    override val id = "home"
    override val topLevel = true
    override val ownHeader = true
    private fun s(id: Int, vararg a: Any) = if (a.isEmpty()) activity.getString(id) else activity.getString(id, *a)
    private fun open(page: String) = (activity as? PageOpener)?.openPage(page)

    override fun build(): View {
        val pal = ui.pal
        val root = ui.column(padH = 16, padV = 12, gap = 14)
        val now = app.services.clock.now()

        // ---- header: greeting + AI state
        root.addView(ui.row(10) {
            addView(ui.column(gap = 2) {
                addView(ui.title(Greeting.greeting(now.toLocalDateTime(), app.settings.userName(), kotlin.random.Random(now.toLocalDate().toEpochDay())).substringBefore('.').take(48), 22f))
                addView(ui.muted(now.format(DateTimeFormatter.ofPattern("EEEE, d MMMM")), 13.5f))
            }, LinearLayout.LayoutParams(0, WRAP, 1f))
            val ai = app.engine.aiReady()
            addView(ui.text(s(if (ai) R.string.home_ai_ready else R.string.home_ai_offline), 12.5f, if (ai) pal.ok else pal.warn, bold = true).apply {
                setPadding(ui.dp(12), ui.dp(6), ui.dp(12), ui.dp(6))
                background = ui.rounded(com.jarvis.assistant.ui.kit.Themes.withAlpha(if (ai) pal.ok else pal.warn, 30), 20)
                setOnClickListener { open("ai") }
            })
        })

        // ---- orb: tap to talk
        // v1.4.2: Settings › Appearance › Home orb - Classic (rings) or Phosphor (the GPU light ring, like the PC's Phosphor style)
        // v1.4.3: any orb style - Classic, Phosphor (no background now), Particles, Glass or Aura
        val style = app.settings.get("OrbStyle", "classic").lowercase()
        val orb = com.jarvis.assistant.ui.kit.Orbs.create(activity, style, pal.accent, pal.accent2, pal.err, darkPage = pal.dark)
        orb.view.contentDescription = s(R.string.home_talk)
        val orbBox = FrameLayout(activity).apply {
            val (w, h) = when (style) { "phosphor" -> 240 to 180; "classic" -> 170 to 170; else -> 190 to 180 }
            addView(orb.view, FrameLayout.LayoutParams(ui.dp(w), ui.dp(h), Gravity.CENTER))
            // a clear layer on top keeps "tap the orb to talk" whatever the orb does with touches
            addView(android.view.View(activity).apply { isClickable = true; contentDescription = s(R.string.home_talk); setOnClickListener { talk() } }, FrameLayout.LayoutParams(MATCH, MATCH))
            isClickable = true; setOnClickListener { talk() }
        }
        orbBox.collectWhileAttached(app.engine.state) { orb.mode = it }
        root.addView(ui.card(padV = 18, gap = 12, radius = 28) {
            addView(orbBox, LinearLayout.LayoutParams(MATCH, ui.dp(180)))
            addView(ui.row(10) {
                addView(ui.button(s(R.string.home_talk), Ui.Kind.PRIMARY, "mic") { talk() }, LinearLayout.LayoutParams(0, WRAP, 1f))
                addView(ui.button(s(R.string.home_type), Ui.Kind.GHOST, "message-circle") { open("chat") }, LinearLayout.LayoutParams(0, WRAP, 1f))
            })
            // JARVIS Live: the floating bar over other apps
            addView(ui.row(12) {
                setPadding(ui.dp(14), ui.dp(12), ui.dp(14), ui.dp(12))
                background = ui.ripple(ui.rounded(com.jarvis.assistant.ui.kit.Themes.withAlpha(pal.accent, 22), 20, com.jarvis.assistant.ui.kit.Themes.withAlpha(pal.accent, 90)), 20)
                isClickable = true; isFocusable = true
                addView(ui.iconBadge("radio", pal.accent, 36))
                addView(ui.column(gap = 2) {
                    addView(ui.text(s(R.string.home_live), 15f, bold = true))
                    if (com.jarvis.assistant.ui.kit.Ui.showDescriptions) addView(ui.muted(s(R.string.home_live_sub), 12.5f))
                }, LinearLayout.LayoutParams(0, WRAP, 1f))
                tooltipText = s(R.string.home_live_sub)
                addView(ui.icon("chevron-right", 18, pal.muted))
                setOnClickListener { com.jarvis.assistant.live.LiveBarService.show(activity) }
            })
        })

        // ---- the PC
        root.addView(ui.sectionHeader(s(R.string.home_pc)))
        val pcCard = ui.card(gap = 8) {}
        fun fillPc(st: LinkStatus) {
            pcCard.removeAllViews()
            val paired = app.linkStore.peers().firstOrNull()
            if (paired == null) {
                val pair = ui.button(s(R.string.home_pair), Ui.Kind.PRIMARY, "link") { open("link") }
                ui.hint(pcCard, s(R.string.link_pair_how), pair, 13.5f)          // the Link page explains it again in full
                pcCard.addView(pair)
                return
            }
            val on = st.pc
            pcCard.addView(ui.row(12) {
                addView(ui.icon("monitor", 24, if (on != null) pal.ok else pal.muted))
                addView(ui.column(gap = 2) {
                    addView(ui.text(paired.name, 16f, bold = true))
                    addView(ui.muted(if (on != null) s(if (on.route == "lan") R.string.link_route_lan else R.string.link_route_relay) else s(R.string.link_state_offline, paired.name), 13f))
                }, LinearLayout.LayoutParams(0, WRAP, 1f))
                if (on != null) addView(ui.iconButton("more-vertical", s(R.string.sheet_title), pal.text, 20) {
                    com.jarvis.assistant.link.PcSheet.show(activity, ui, app, viewScope) { open(it) }
                }) else addView(ui.icon("chevron-right", 18, pal.muted))
                isClickable = true; setOnClickListener { open("link") }
                // v1.4.2: long press = the PC controls sheet
                setOnLongClickListener { if (on != null) { com.jarvis.assistant.link.PcSheet.show(activity, ui, app, viewScope) { open(it) }; true } else false }
            })
            if (on != null) {
                val p = on.presence
                val bits = ArrayList<String>()
                (p["battery"] as? Number)?.let { bits += s(R.string.link_pc_battery, it.toInt()) }
                val cpu = (p["cpu"] as? Number)?.toInt(); val ram = (p["ram"] as? Number)?.toInt()
                if (cpu != null && ram != null) bits += s(R.string.link_pc_cpu, cpu, ram)
                (p["playing"] as? String)?.takeIf { it.isNotBlank() }?.let { bits += s(R.string.link_pc_playing, it) }
                if (bits.isNotEmpty()) pcCard.addView(ui.muted(bits.joinToString(" · "), 13f))
                // v1.4.1: an even 4 x 2 grid of quick tiles (icon + short label) instead of buttons that wrapped one per line
                val tiles = ArrayList<android.view.View>()
                fun pickFiles() {
                    val pick = android.content.Intent(android.content.Intent.ACTION_OPEN_DOCUMENT).addCategory(android.content.Intent.CATEGORY_OPENABLE)
                        .setType("*/*").putExtra(android.content.Intent.EXTRA_ALLOW_MULTIPLE, true)
                    activity.launchForResult(pick) { _, data ->
                        val uris = ArrayList<android.net.Uri>()
                        data?.data?.let { uris += it }
                        data?.clipData?.let { cd -> for (i in 0 until cd.itemCount) uris += cd.getItemAt(i).uri }
                        if (uris.isEmpty()) return@launchForResult
                        val send = android.content.Intent(activity, com.jarvis.assistant.link.ShareToPcActivity::class.java)
                            .setAction(if (uris.size == 1) android.content.Intent.ACTION_SEND else android.content.Intent.ACTION_SEND_MULTIPLE)
                            .addFlags(android.content.Intent.FLAG_GRANT_READ_URI_PERMISSION)
                        if (uris.size == 1) send.putExtra(android.content.Intent.EXTRA_STREAM, uris[0]) else send.putParcelableArrayListExtra(android.content.Intent.EXTRA_STREAM, uris)
                        activity.startActivity(send)
                    }
                }
                fun tile(label: String, icon: String, more: com.jarvis.assistant.link.PcMenus.Kind? = null, go: () -> Unit) {
                    tiles += ui.column(gap = 6) {
                        gravity = android.view.Gravity.CENTER_HORIZONTAL
                        setPadding(ui.dp(2), ui.dp(10), ui.dp(2), ui.dp(8))
                        background = ui.ripple(null, 16)
                        isClickable = true; isFocusable = true; contentDescription = label
                        addView(android.widget.FrameLayout(activity).apply {
                            background = ui.rounded(com.jarvis.assistant.ui.kit.Themes.withAlpha(pal.accent, 30), 14)
                            addView(ui.icon(icon, 20, pal.accent), android.widget.FrameLayout.LayoutParams(ui.dp(20), ui.dp(20), android.view.Gravity.CENTER))
                        }, LinearLayout.LayoutParams(ui.dp(44), ui.dp(44)))
                        addView(ui.text(label, 11.5f, pal.text, maxLines = 2, center = true))
                        setOnClickListener { go() }
                        if (more != null) setOnLongClickListener { com.jarvis.assistant.link.PcMenus.open(activity, ui, app, viewScope, more, { open(it) }, { pickFiles() }); true }
                        tooltipText = label
                    }
                }
                fun act(label: String, icon: String, tool: String, args: Map<String, Any?>, more: com.jarvis.assistant.link.PcMenus.Kind? = null) = tile(label, icon, more) {
                    viewScope.launch { com.jarvis.assistant.link.LinkUi.received(activity, app.link.toolOnPc(tool, args).text) }
                }
                act(s(R.string.home_t_play), "play", "media", mapOf("action" to "toggle"), com.jarvis.assistant.link.PcMenus.Kind.MEDIA)
                act(s(R.string.home_t_vol), "volume-2", "system", mapOf("action" to "volume_up"), com.jarvis.assistant.link.PcMenus.Kind.VOLUME)
                act(s(R.string.home_t_lock), "lock", "system", mapOf("action" to "lock"), com.jarvis.assistant.link.PcMenus.Kind.POWER)
                tile(s(R.string.home_t_clip), "clipboard", com.jarvis.assistant.link.PcMenus.Kind.CLIPBOARD) {
                    activity.startActivity(android.content.Intent(activity, com.jarvis.assistant.link.ShareToPcActivity::class.java).setAction(com.jarvis.assistant.link.ShareToPcActivity.ACTION_SEND_CLIPBOARD))
                }
                tile(s(R.string.home_t_file), "upload", com.jarvis.assistant.link.PcMenus.Kind.FILE) { pickFiles() }
                tile(s(R.string.home_t_windows), "monitor", com.jarvis.assistant.link.PcMenus.Kind.WINDOWS) { com.jarvis.assistant.ui.link.LinkScreen.startTab = "control"; open("link") }
                tile(s(R.string.home_t_barndoor), "shield", com.jarvis.assistant.link.PcMenus.Kind.BARNDOOR) { com.jarvis.assistant.ui.link.LinkScreen.startTab = "control"; open("link") }
                tile(s(R.string.home_t_map), "map-pin", com.jarvis.assistant.link.PcMenus.Kind.MAP) { open("live_map") }
                val grid = ui.column(gap = 2)
                tiles.chunked(4).forEach { rowTiles ->
                    grid.addView(ui.row(4) { rowTiles.forEach { addView(it, LinearLayout.LayoutParams(0, WRAP, 1f)) } }, LinearLayout.LayoutParams(MATCH, WRAP))
                }
                val flow = grid
                pcCard.addView(flow, LinearLayout.LayoutParams(MATCH, WRAP))
            }
        }
        fillPc(app.link.status.value)
        pcCard.collectWhileAttached(app.link.status) { fillPc(it) }
        root.addView(pcCard)
        root.addView(com.jarvis.assistant.link.Transfers.card(ui, app.link))

        // ---- today
        root.addView(ui.sectionHeader(s(R.string.home_today)))
        val today = ui.card(gap = 6) { addView(ui.muted("…")) }
        root.addView(today)
        viewScope.launch {
            val nowL = app.services.clock.now().toLocalDateTime()
            val items = withContext(Dispatchers.IO) { try { app.reminderService.upcoming().filter { it.due.toLocalDate() == nowL.toLocalDate() }.take(4) } catch (e: Exception) { emptyList() } }
            today.removeAllViews()
            if (items.isEmpty()) today.addView(ui.muted(s(R.string.home_nothing_today), 13.5f))
            items.forEach { r -> today.addView(ui.row(10) { addView(ui.icon("bell", 18, pal.accent)); addView(ui.text("${TimeParser.nice(r.due, nowL)} · ${r.text}", 14.5f, maxLines = 2), LinearLayout.LayoutParams(0, WRAP, 1f)) }) }
            today.setOnClickListener { open("reminders") }
        }

        // ---- memory
        root.addView(ui.sectionHeader(s(R.string.home_memory)))
        val v = app.brain.vault
        val recent = v.all().filter { it.type != "daily" }.sortedByDescending { it.rev }.take(3)
        root.addView(ui.card(gap = 6) {
            val (nodes, edges) = v.graph()
            addView(ui.muted(s(R.string.brain_sub, nodes.size, edges.size), 13f))
            recent.forEach { n -> addView(ui.text("• ${n.title}" + (n.facts.firstOrNull()?.let { " - " + com.jarvis.core.brain.Capture.stripLinks(it) } ?: ""), 14.5f, maxLines = 1)) }
            addView(ui.button(s(R.string.brain_open), Ui.Kind.GHOST, "database") { open("brain") })
        })

        // ---- shortcuts
        root.addView(ui.sectionHeader(s(R.string.home_shortcuts)))
        // two-column grid of tiles
        val items = listOf(
            Triple(R.string.ui_tab_library, "folder", "library"), Triple(R.string.ui_tab_reminders, "bell", "reminders"),
            Triple(R.string.link_title, "smartphone", "link"), Triple(R.string.ui_set_ai, "cpu", "ai"), Triple(R.string.ui_perm_title, "shield", "permissions"),
            Triple(R.string.ui_tab_settings, "settings", "settings"),
        )
        items.chunked(2).forEach { pair ->
            root.addView(ui.row(10) {
                pair.forEach { (label, icon, page) ->
                    addView(ui.column(14, 14, 10) {
                        background = ui.ripple(ui.glass(20), 20); isClickable = true; isFocusable = true; contentDescription = s(label)
                        addView(ui.iconBadge(icon, pal.accent, 34))
                        addView(ui.text(s(label), 14.5f, bold = true, maxLines = 1))
                        setOnClickListener { open(page) }
                    }, LinearLayout.LayoutParams(0, WRAP, 1f))
                }
                if (pair.size == 1) addView(View(activity), LinearLayout.LayoutParams(0, 1, 1f))
            }, LinearLayout.LayoutParams(MATCH, WRAP))
        }
        root.addView(ui.spacer(96)) // room for the floating navigation pill
        return ui.scroll(root)
    }

    private fun talk() {
        open("chat")
        (host.current as? ChatScreen)?.let { chat -> chat.startListeningNow() }
    }
}
