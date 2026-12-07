package com.jarvis.assistant.ui.settings

import android.widget.LinearLayout
import com.jarvis.assistant.R
import com.jarvis.core.model.Requirement
import com.jarvis.core.ports.PermState

/** The Settings tab: a short status summary and a door to every section. Nothing here changes a setting by itself. */
class SettingsHomeScreen : SettingsPage() {
    override val id = "settings"
    override val topLevel = true
    override fun title() = s(R.string.ui_tab_settings)
    override fun onActivityResumed() { host.rebuild() }

    private fun open(id: String) { com.jarvis.assistant.ui.Screens.create(id)?.let { host.push(it) } }

    // ------------------------------------------------------------------------------------------------ v1.4.1: search across every page
    private data class Hit(val title: String, val sub: String, val page: String, val pageTitle: String, val tab: String?)
    private var index: List<Hit>? = null

    private val searchPages = listOf("settings:ai", "permissions", "settings:assistant", "settings:brain", "settings:general", "settings:voice",
        "settings:wake", "settings:island", "settings:lock", "settings:integrations", "settings:storage", "settings:appearance",
        "settings:diagnostics", "settings:about") + com.jarvis.assistant.ui.link.LinkScreen.TABS.map { "link#$it" }

    /** Builds each settings page once (off screen) and remembers its row titles, so the search finds every switch and slider by name. */
    private fun buildIndex(): List<Hit> {
        index?.let { return it }
        val out = ArrayList<Hit>()
        val titleMin = 14.2f * activity.resources.displayMetrics.scaledDensity
        for (spec in searchPages) {
            val (id, tab) = spec.split("#").let { it[0] to it.getOrNull(1) }
            try {
                if (tab != null) com.jarvis.assistant.ui.link.LinkScreen.startTab = tab
                val sc = com.jarvis.assistant.ui.Screens.create(id) ?: continue
                sc.host = host
                val v = sc.buildView()
                val pageTitle = sc.title() + (if (tab != null) " › " + tab.replaceFirstChar { it.uppercase() } else "")
                fun walk(x: android.view.View) {
                    if (x is android.widget.TextView && x !is android.widget.EditText) {
                        val t = x.text?.toString()?.trim().orEmpty()
                        if (t.length in 3..70 && x.textSize >= titleMin && x.textSize < titleMin * 1.5f) {
                            val par = x.parent as? android.view.ViewGroup
                            val sub = par?.let { pg -> (0 until pg.childCount).map { pg.getChildAt(it) }.filterIsInstance<android.widget.TextView>()
                                .firstOrNull { it !== x }?.text?.toString() }.orEmpty()
                            if (out.none { it.title == t && it.page == id }) out += Hit(t, sub, id, pageTitle, tab)
                        }
                    }
                    if (x is android.view.ViewGroup) for (i in 0 until x.childCount) walk(x.getChildAt(i))
                }
                walk(v)
                sc.destroyView()
            } catch (e: Exception) {
                app.appLog.w("Settings", "search index: $spec skipped (${e.javaClass.simpleName})")
            } finally {
                com.jarvis.assistant.ui.link.LinkScreen.startTab = null
            }
        }
        index = out
        return out
    }

    private fun showResults(box: LinearLayout, q: String) {
        box.removeAllViews()
        val words = q.lowercase().split(Regex("\\s+")).filter { it.isNotBlank() }
        val hits = buildIndex().map { h -> h to words.sumOf { w -> (if (h.title.lowercase().contains(w)) 3 else 0) + (if (h.sub.lowercase().contains(w)) 1 else 0) +
                (if (h.pageTitle.lowercase().contains(w)) 1 else 0) } }
            .filter { (h, score) -> score > 0 && words.all { w -> "${h.title} ${h.sub} ${h.pageTitle}".lowercase().contains(w) } }
            .sortedByDescending { it.second }.take(30).map { it.first }
        if (hits.isEmpty()) { box.addView(ui.muted(s(R.string.set_search_none, q), 14f).apply { setPadding(ui.dp(8), ui.dp(12), ui.dp(8), 0) }); return }
        box.group(s(R.string.set_search_results, hits.size)) {
            hits.forEach { h ->
                link(h.title, h.pageTitle + if (h.sub.isNotBlank() && h.sub.length < 90) " · " + h.sub else "", null) {
                    SettingsPage.highlight = h.title
                    if (h.tab != null) com.jarvis.assistant.ui.link.LinkScreen.startTab = h.tab
                    open(h.page)
                }
            }
        }
    }

    override fun fill(c: LinearLayout) {
        val results = ui.column(gap = 10).apply { visibility = android.view.View.GONE }
        val normal = ui.column(gap = 10)
        val search = ui.field(s(R.string.set_search_hint)) { q ->
            val on = q.isNotBlank()
            normal.visibility = if (on) android.view.View.GONE else android.view.View.VISIBLE
            results.visibility = if (on) android.view.View.VISIBLE else android.view.View.GONE
            if (on) showResults(results, q.trim())
        }
        search.inputType = android.text.InputType.TYPE_CLASS_TEXT
        search.setCompoundDrawablePadding(ui.dp(10))
        c.addView(search, LinearLayout.LayoutParams(com.jarvis.assistant.ui.kit.MATCH, com.jarvis.assistant.ui.kit.WRAP).apply { topMargin = ui.dp(4) })
        c.addView(results)
        c.addView(normal)
        fillGroups(normal)
    }

    private fun fillGroups(c: LinearLayout) {
        val p = app.permissions
        val granted = p.allRequirements().count { p.state(it) == PermState.GRANTED }
        val aiState = if (p.hasAnyProvider()) s(R.string.ui_set_ai_ready) else s(R.string.ui_set_ai_none)

        c.group(s(R.string.ui_set_setup)) {
            link(s(R.string.ui_set_ai), s(R.string.ui_set_ai_sub), "cpu", aiState) { open("settings:ai") }
            link(s(R.string.ui_perm_title), s(R.string.ui_set_perm_sub), "shield", s(R.string.ui_set_perm_value, granted, p.allRequirements().size)) { open("permissions") }
            link(s(R.string.ui_set_assistant), s(R.string.ui_set_assistant_sub), "home", if (p.state(Requirement.ASSISTANT_ROLE) == PermState.GRANTED) s(R.string.ui_yes) else s(R.string.ui_no)) { open("settings:assistant") }
            val st = app.link.status.value
            link(s(R.string.link_title), s(R.string.link_handoff_sub), "smartphone", st.pc?.peer?.name ?: if (app.linkStore.peers().isEmpty()) s(R.string.ui_no) else "…") { open("link") }
            link(s(R.string.brain_settings), s(R.string.brain_settings_sub), "database") { open("settings:brain") }
        }
        c.group(s(R.string.ui_set_assistant_group)) {
            link(s(R.string.ui_set_general), null, "user") { open("settings:general") }
            link(s(R.string.ui_set_voice), s(R.string.ui_set_voice_sub), "volume-2") { open("settings:voice") }
            link(s(R.string.ui_set_wake), s(R.string.ui_set_wake_sub), "mic") { open("settings:wake") }
        }
        c.group(s(R.string.ui_set_surfaces)) {
            link(s(R.string.ui_set_island), s(R.string.ui_set_island_sub), "minimize-2") { open("settings:island") }
            link(s(R.string.ui_set_lock), s(R.string.ui_set_lock_sub), "lock") { open("settings:lock") }
            link(s(R.string.ui_set_integrations), s(R.string.ui_set_integrations_sub), "bell") { open("settings:integrations") }
        }
        c.group(s(R.string.ui_set_data)) {
            link(s(R.string.ui_set_storage), s(R.string.ui_set_storage_sub), "folder") { open("settings:storage") }
            link(s(R.string.ui_set_appearance), null, "sun") { open("settings:appearance") }
        }
        c.group(s(R.string.ui_set_help)) {
            link(s(R.string.ui_cap_title), s(R.string.ui_set_cap_sub), "help-circle") { open("capabilities") }
            link(s(R.string.ui_set_diagnostics), s(R.string.ui_set_diag_sub), "activity") { open("settings:diagnostics") }
            link(s(R.string.ui_set_about), null, "info") { open("settings:about") }
        }
    }
}
