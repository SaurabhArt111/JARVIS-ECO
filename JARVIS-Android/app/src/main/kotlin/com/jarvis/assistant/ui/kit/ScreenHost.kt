package com.jarvis.assistant.ui.kit

import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.TextView

/**
 * Title bar + content + bottom navigation, and a back stack of [Screen]s, built in code. Handles insets (status bar, cutout, gesture bar, keyboard) and keeps the
 * content to a readable width (<= 720 dp) on tablets and unfolded foldables.
 */
class ScreenHost(val activity: BaseActivity, private val tabs: List<Tab>, private val factory: (String) -> Screen?) {
    data class Tab(val id: String, val label: String, val icon: String)

    private val stack = ArrayList<Screen>()
    val root = FrameLayout(activity)
    /** Portrait: [column] only (top bar, content, bottom tabs). Landscape on a phone: a navigation rail beside [column], so the content keeps its height. */
    private val page = LinearLayout(activity).apply { orientation = LinearLayout.HORIZONTAL }
    private val column = LinearLayout(activity).apply { orientation = LinearLayout.VERTICAL }
    private var rail = false
    private val topBar = LinearLayout(activity).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
    private val content = FrameLayout(activity)
    private val nav = LinearLayout(activity).apply { orientation = LinearLayout.HORIZONTAL }
    private var insets = InsetsPx(0, 0, 0, 0, 0)

    val ui: Ui get() = activity.ui
    /** False for a sheet that does not reach the top of the screen (the long-press-Home assistant): no status-bar padding at its top. */
    var topInsetEnabled = true
    val current: Screen? get() = stack.lastOrNull()
    val depth: Int get() = stack.size

    init {
        column.addView(topBar, LinearLayout.LayoutParams(MATCH, WRAP))
        column.addView(content, LinearLayout.LayoutParams(MATCH, 0, 1f))
        page.addView(column, LinearLayout.LayoutParams(0, MATCH, 1f))
        arrangeNav()
        root.addView(page, FrameLayout.LayoutParams(MATCH, MATCH, Gravity.CENTER_HORIZONTAL))
        Edge.listen(root) { insets = it; applyInsets() }
    }

    /** Landscape on a phone (short screen): tabs become a rail on the side instead of a bar that eats a fifth of the height. */
    private fun wantsRail(): Boolean {
        val dm = activity.resources.displayMetrics
        val hDp = dm.heightPixels / dm.density
        return dm.widthPixels > dm.heightPixels && hDp < 600
    }

    private fun arrangeNav() {
        rail = wantsRail()
        (nav.parent as? ViewGroup)?.removeView(nav)
        if (rail) page.addView(nav, 0, LinearLayout.LayoutParams(WRAP, MATCH))
        else column.addView(nav, LinearLayout.LayoutParams(MATCH, WRAP))
    }

    // ------------------------------------------------------------------------------------------------ navigation
    fun openTab(id: String) {
        val s = factory(id) ?: return
        if (stack.size == 1 && stack[0].id == id) return
        val old = ArrayList(stack); stack.clear()
        old.forEach { it.onHidden(); it.destroyView(); it.onClosed() }
        attach(s)
    }

    fun push(s: Screen) { current?.let { it.onHidden(); it.destroyView() }; attach(s) }

    private fun attach(s: Screen) {
        s.host = this
        stack.add(s)
        render()
        s.onShown()
    }

    /** Goes back one screen. False when already at the root (the activity decides what to do). */
    fun back(): Boolean {
        val top = current ?: return false
        if (top.onBack()) return true
        if (stack.size <= 1) return false
        stack.removeAt(stack.lastIndex)
        top.onHidden(); top.destroyView(); top.onClosed()
        render()
        current?.onShown()
        return true
    }

    /** Rebuilds the visible screen (rotation, theme/font change). View models are kept. */
    fun rebuild() { render() }

    fun saveIds(): ArrayList<String> = ArrayList(stack.map { it.id })

    fun restore(ids: List<String>): Boolean {
        val screens = ids.mapNotNull { factory(it) }
        if (screens.isEmpty()) return false
        screens.forEach { s -> s.host = this; stack.add(s) }
        render(); current?.onShown()
        return true
    }

    fun onActivityResumed() { current?.onActivityResumed() }

    // ------------------------------------------------------------------------------------------------ drawing
    private fun render() {
        val s = current ?: return
        val ui = ui
        if (rail != wantsRail()) arrangeNav()
        root.background = Themes.backdrop(ui.pal)
        content.removeAllViews()
        content.addView(s.buildView(), FrameLayout.LayoutParams(MATCH, MATCH))
        buildTopBar(s)
        buildNav(s)
        applyInsets()
    }

    private fun buildTopBar(s: Screen) {
        topBar.removeAllViews()
        if (s.ownHeader) { topBar.visibility = View.GONE; return }
        topBar.visibility = View.VISIBLE
        val ui = ui
        if (!s.topLevel && stack.size > 1) topBar.addView(ui.iconButton("chevron-left", "Back") { activity.onBackPressed() })
        else topBar.addView(View(activity), LinearLayout.LayoutParams(ui.dp(12), 1))
        topBar.addView(ui.text(s.title(), 22f, bold = true, maxLines = 1).apply { (this as TextView).contentDescription = s.title() }, LinearLayout.LayoutParams(0, WRAP, 1f))
        s.actions().forEach { a -> topBar.addView(ui.iconButton(a.icon, a.description) { a.run() }) }
        topBar.minimumHeight = ui.dp(56)
    }

    /**
     * Floating "pill" navigation (v1.0): a glass capsule that hovers above the bottom edge (portrait) or a slim rail of round buttons (landscape).
     * The selected tab is a gradient pill with its label; the others are icons only, so five tabs fit even at large font sizes.
     */
    private fun buildNav(s: Screen) {
        nav.removeAllViews()
        val ui = ui
        if (!s.topLevel) { nav.visibility = View.GONE; return }
        nav.visibility = View.VISIBLE
        nav.orientation = if (rail) LinearLayout.VERTICAL else LinearLayout.HORIZONTAL
        nav.gravity = Gravity.CENTER
        nav.background = null

        val capsule = LinearLayout(activity).apply {
            orientation = if (rail) LinearLayout.VERTICAL else LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER
            background = ui.glass(if (rail) 28 else 32, Themes.withAlpha(ui.pal.panel, 245))
            elevation = ui.dpf(10f)
            setPadding(ui.dp(6), ui.dp(6), ui.dp(6), ui.dp(6))
        }
        tabs.forEach { t ->
            val sel = stack.firstOrNull()?.id == t.id
            val tint = if (sel) ui.pal.onAccent else ui.pal.muted
            val item = LinearLayout(activity).apply {
                orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER
                minimumHeight = ui.dp(48); minimumWidth = ui.dp(48)
                setPadding(ui.dp(if (sel && !rail) 16 else 12), 0, ui.dp(if (sel && !rail) 18 else 12), 0)
                background = if (sel) ui.ripple(ui.gradient(24), 24) else ui.ripple(null, 24)
                isClickable = true; isFocusable = true
                contentDescription = t.label + if (sel) ", selected" else ""
                addView(ui.icon(t.icon, 22, tint))
                if (sel && !rail) addView(ui.text(t.label, 13f, tint, bold = true, maxLines = 1).apply { setPadding(ui.dp(8), 0, 0, 0) })
                setOnClickListener { openTab(t.id) }
            }
            val lp = if (rail) LinearLayout.LayoutParams(ui.dp(52), ui.dp(52)).apply { setMargins(0, ui.dp(3), 0, ui.dp(3)) }
                     else LinearLayout.LayoutParams(WRAP, ui.dp(48)).apply { setMargins(ui.dp(2), 0, ui.dp(2), 0) }
            capsule.addView(item, lp)
        }
        nav.addView(capsule, LinearLayout.LayoutParams(WRAP, WRAP))
    }

    /** v1.1: a floating PILL island sits below the status bar and would cover the title, so the page starts lower while it is shown in the app. */
    private fun islandRoom(): Int {
        val s = activity.container.settings
        if (!topInsetEnabled || !s.flag(com.jarvis.core.settings.Keys.ISLAND_ENABLED, false) || s.flag(com.jarvis.core.settings.Keys.ISLAND_HIDE_IN_APP, false)) return 0
        return if (s.get(com.jarvis.core.settings.Keys.ISLAND_STYLE, "ring").equals("pill", true) && !rail) ui.dp(40) else 0
    }

    private fun applyInsets() {
        val ui = ui
        val i0 = if (topInsetEnabled) insets else insets.copy(top = 0)
        val i = i0.copy(top = i0.top + islandRoom())
        val screenW = activity.resources.displayMetrics.widthPixels
        val maxW = ui.dp(720)
        val availW = screenW - i.left - i.right
        val w = if (availW > maxW) maxW else MATCH
        (page.layoutParams as FrameLayout.LayoutParams).apply { width = w; gravity = Gravity.CENTER_HORIZONTAL }
        root.setPadding(i.left, 0, i.right, 0)
        topBar.setPadding(ui.dp(4), i.top, ui.dp(4), 0)
        val imeUp = i.imeBottom > i.bottom
        val tabsShown = current?.topLevel == true && !imeUp
        nav.visibility = if (tabsShown) View.VISIBLE else View.GONE
        if (rail) {
            nav.setPadding(ui.dp(10), i.top, ui.dp(4), i.bottom)                      // rail: clear of the status bar and the gesture bar
            content.setPadding(0, if (current?.ownHeader == true) i.top else 0, 0, maxOf(i.bottom, i.imeBottom))
        } else {
            nav.setPadding(ui.dp(16), ui.dp(6), ui.dp(16), i.bottom + ui.dp(10))      // floating pill: always above the gesture handle
            content.setPadding(0, if (current?.ownHeader == true) i.top else 0, 0, if (tabsShown) 0 else maxOf(i.bottom, i.imeBottom))
        }
        page.requestLayout()
    }
}
