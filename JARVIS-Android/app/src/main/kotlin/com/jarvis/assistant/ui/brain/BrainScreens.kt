package com.jarvis.assistant.ui.brain

import android.annotation.SuppressLint
import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.view.GestureDetector
import android.view.MotionEvent
import android.view.ScaleGestureDetector
import android.view.View
import android.widget.EditText
import android.widget.LinearLayout
import com.jarvis.assistant.R
import com.jarvis.assistant.ui.kit.Dialogs
import com.jarvis.assistant.ui.kit.MATCH
import com.jarvis.assistant.ui.kit.Screen
import com.jarvis.assistant.ui.kit.TopAction
import com.jarvis.assistant.ui.kit.Ui
import com.jarvis.assistant.ui.kit.WRAP
import com.jarvis.core.brain.Capture
import com.jarvis.core.brain.Vault
import kotlin.math.hypot
import kotlin.math.max
import kotlin.math.min
import kotlin.math.sqrt

internal val TYPE_COLORS = mapOf(
    "person" to "#4C9BFF", "place" to "#34D17A", "project" to "#FF9F0A", "fact" to "#BF5AF2", "preference" to "#FF6B9A", "command" to "#FFD60A",
    "device" to "#64D2FF", "topic" to "#9CA3B0", "event" to "#FF6259", "daily" to "#6A7280",
)
internal val TYPE_ICONS = mapOf(
    "person" to "user", "place" to "globe", "project" to "layers", "fact" to "info", "preference" to "star", "command" to "zap", "device" to "smartphone",
    "topic" to "hash", "event" to "calendar", "daily" to "calendar",
)

/** The Brain tab: everything JARVIS remembers (docs/BRAIN.md), searchable, by kind; tap a note to read or edit it; the graph shows how it connects. */
class BrainScreen : Screen() {
    override val id = "brain"
    override val topLevel = true
    override fun title() = activity.getString(R.string.brain_title)
    private fun s(id: Int, vararg a: Any) = if (a.isEmpty()) activity.getString(id) else activity.getString(id, *a)

    private var query = ""
    private var filter = "all"
    private var listHost: LinearLayout? = null

    override fun actions(): List<TopAction> = listOf(
        TopAction("share-2", s(R.string.brain_graph)) { host.push(GraphScreen()) },
        TopAction("plus", s(R.string.brain_new)) { newNote() },
    )

    override fun onShown() { app.brain.vault.scan(); refill() }

    override fun build(): View {
        val v = app.brain.vault
        val (nodes, edges) = v.graph()
        val root = ui.column(padH = 16, padV = 8, gap = 10)
        root.addView(ui.muted(s(R.string.brain_sub, nodes.size, edges.size), 13f))
        root.addView(ui.field(s(R.string.brain_search_hint), query) { query = it; refill() })
        val chips = ui.row(8)
        listOf("all" to R.string.brain_all, "person" to R.string.brain_people, "place" to R.string.brain_places, "project" to R.string.brain_projects,
            "fact" to R.string.brain_facts, "command" to R.string.brain_commands, "daily" to R.string.brain_daily).forEach { (k, label) ->
            chips.addView(ui.chip(s(label), filter == k) { filter = k; host.rebuild() })
        }
        root.addView(ui.hscroll(chips))
        val list = ui.column(gap = 8)
        listHost = list
        root.addView(list)
        refill()
        root.addView(ui.spacer(64))
        return ui.scroll(root)
    }

    private fun refill() {
        val list = listHost ?: return
        list.removeAllViews()
        val q = query.trim().lowercase()
        var notes = app.brain.vault.all().filter {
            when (filter) {
                "all" -> it.type != "daily"
                "fact" -> it.type == "fact" || it.type == "preference"
                else -> it.type == filter
            }
        }
        if (q.isNotEmpty()) notes = notes.filter { n -> q in n.title.lowercase() || n.aliases.any { q in it.lowercase() } || q in n.body.lowercase() }
        notes = if (filter == "daily") notes.sortedByDescending { it.title } else notes.sortedBy { it.title.lowercase() }
        if (notes.isEmpty()) { list.addView(ui.emptyState("database", s(R.string.brain_empty_title), s(R.string.brain_empty_body))); return }
        for (n in notes.take(500)) {
            val color = Color.parseColor(TYPE_COLORS[n.type] ?: "#9CA3B0")
            val sub = (if (n.type == "command") Capture.commandSteps(n).joinToString(" → ") else n.facts.firstOrNull()?.let { Capture.stripLinks(it) }).orEmpty()
            list.addView(ui.card(padV = 12, gap = 4) {
                addView(ui.row(12) {
                    addView(ui.icon(TYPE_ICONS[n.type] ?: "hash", 20, color))
                    addView(ui.column(gap = 2) {
                        addView(ui.text(n.title, 15.5f, bold = true, maxLines = 1))
                        if (sub.isNotEmpty()) addView(ui.muted(sub, 13f, maxLines = 2))
                    }, LinearLayout.LayoutParams(0, WRAP, 1f))
                    addView(ui.icon("chevron-right", 18, ui.pal.muted))
                })
                isClickable = true; isFocusable = true
                background = ui.ripple(ui.rounded(ui.pal.panel, 18), 18)
                setOnClickListener { host.push(NoteScreen(n.id)) }
            })
        }
    }

    private fun newNote() {
        Dialogs.input(activity, ui, s(R.string.brain_new), s(R.string.brain_new_title)) { title ->
            if (title.isBlank()) return@input
            val kinds = listOf("topic", "person", "place", "project", "fact", "preference", "command")
            Dialogs.choose(activity, ui, s(R.string.brain_new), kinds) { i ->
                val n = app.brain.vault.find(title.trim()) ?: app.brain.vault.create(title.trim(), kinds[i])
                host.push(NoteScreen(n.id))
            }
        }
    }
}

/** One note: its facts, links (tap to open, or create a missing one), backlinks, edit as Markdown, delete (asks first; removed on the PC too). */
class NoteScreen(private val noteId: String) : Screen() {
    override val id = "brain:note:$noteId"
    private fun s(id: Int, vararg a: Any) = if (a.isEmpty()) activity.getString(id) else activity.getString(id, *a)
    private var editing = false
    override fun title() = app.brain.vault.get(noteId)?.title ?: activity.getString(R.string.brain_title)

    override fun actions(): List<TopAction> = listOf(
        TopAction(if (editing) "x" else "edit-3", s(R.string.brain_edit)) { editing = !editing; host.rebuild() },
        TopAction("trash-2", s(R.string.brain_delete)) { delete() },
    )

    override fun build(): View {
        val v = app.brain.vault
        val n = v.get(noteId) ?: return ui.emptyState("database", s(R.string.brain_title), s(R.string.brain_no_facts))
        val root = ui.column(padH = 16, padV = 8, gap = 10)
        val color = Color.parseColor(TYPE_COLORS[n.type] ?: "#9CA3B0")
        root.addView(ui.row(10) {
            addView(ui.icon(TYPE_ICONS[n.type] ?: "hash", 22, color))
            addView(ui.muted(n.type + (if (n.aliases.isNotEmpty()) " · " + s(R.string.brain_also, n.aliases.joinToString(", ")) else ""), 13f), LinearLayout.LayoutParams(0, WRAP, 1f))
        })
        if (editing) {
            val ed: EditText = ui.field("Markdown", n.serialize(), multiline = true).apply { typeface = android.graphics.Typeface.MONOSPACE; textSize = 13f; minLines = 12 }
            root.addView(ed, LinearLayout.LayoutParams(MATCH, WRAP))
            root.addView(ui.button(s(R.string.brain_save), Ui.Kind.PRIMARY, "save") {
                v.saveText(noteId, ed.text.toString())
                editing = false
                host.rebuild()
            })
            return ui.scroll(root)
        }
        val facts = if (n.type == "command") Capture.commandSteps(n).mapIndexed { i, st -> "${i + 1}. $st" } else n.facts.map { Capture.stripLinks(it) }
        root.addView(ui.card(gap = 8) {
            if (facts.isEmpty()) addView(ui.muted(s(R.string.brain_no_facts)))
            facts.forEach { f -> addView(ui.text("•  $f", 15f)) }
        })
        if (n.links.isNotEmpty()) {
            root.addView(ui.sectionHeader(s(R.string.brain_links)))
            val flow = com.jarvis.assistant.ui.kit.FlowLayout(activity, ui.dp(8))
            n.links.forEach { l -> flow.addView(ui.chip(l, v.find(l) != null) { openOrCreate(l) }) }
            root.addView(flow, LinearLayout.LayoutParams(MATCH, WRAP))
        }
        val back = v.backlinks(n)
        if (back.isNotEmpty()) {
            root.addView(ui.sectionHeader(s(R.string.brain_backlinks)))
            val flow = com.jarvis.assistant.ui.kit.FlowLayout(activity, ui.dp(8))
            back.forEach { b -> flow.addView(ui.chip(b.title, true) { host.push(NoteScreen(b.id)) }) }
            root.addView(flow, LinearLayout.LayoutParams(MATCH, WRAP))
        }
        root.addView(ui.muted(n.path + " · " + n.device, 11.5f))
        return ui.scroll(root)
    }

    private fun openOrCreate(title: String) {
        val v = app.brain.vault
        val found = v.find(title)
        if (found != null) { host.push(NoteScreen(found.id)); return }
        Dialogs.confirm(activity, ui, s(R.string.brain_new), s(R.string.brain_create_link, title), s(R.string.brain_new)) { host.push(NoteScreen(v.create(title, "topic").id)) }
    }

    private fun delete() {
        val n = app.brain.vault.get(noteId) ?: return
        Dialogs.confirm(activity, ui, s(R.string.brain_delete), s(R.string.brain_delete_confirm, n.title), s(R.string.brain_delete), danger = true) {
            app.brain.vault.delete(noteId)
            host.back()
        }
    }
}

/** The graph of the notes: drag to pan, pinch to zoom, tap a dot to open the note. */
class GraphScreen : Screen() {
    override val id = "brain:graph"
    override fun title() = activity.getString(R.string.brain_graph)
    override fun build(): View {
        val (nodes, edges) = app.brain.vault.graph()
        return GraphView(activity, ui, nodes.filter { it.type != "daily" }, edges) { id -> host.push(NoteScreen(id)) }
    }
}

@SuppressLint("ViewConstructor")
class GraphView(ctx: Context, private val ui: Ui, private val nodes: List<Vault.GraphNode>, edges0: List<Pair<String, String>>, private val onOpen: (String) -> Unit) : View(ctx) {
    private val ids = nodes.map { it.id }.toSet()
    private val edges = edges0.filter { it.first in ids && it.second in ids }
    private val pos = HashMap<String, FloatArray>()
    private var zoom = 1f
    private var offX = 0f
    private var offY = 0f
    private val line = Paint(Paint.ANTI_ALIAS_FLAG).apply { strokeWidth = ui.dpf(1.2f); color = Color.argb(90, 150, 156, 170) }
    private val dot = Paint(Paint.ANTI_ALIAS_FLAG)
    private val ring = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.STROKE; strokeWidth = ui.dpf(1.5f); color = ui.pal.panel }
    private val label = Paint(Paint.ANTI_ALIAS_FLAG).apply { textSize = ui.dpf(11f); color = ui.pal.text; textAlign = Paint.Align.CENTER }

    private val scaler = ScaleGestureDetector(ctx, object : ScaleGestureDetector.SimpleOnScaleGestureListener() {
        override fun onScale(d: ScaleGestureDetector): Boolean { zoom = (zoom * d.scaleFactor).coerceIn(0.3f, 4f); invalidate(); return true }
    })
    private val gestures = GestureDetector(ctx, object : GestureDetector.SimpleOnGestureListener() {
        override fun onScroll(e1: MotionEvent?, e2: MotionEvent, dx: Float, dy: Float): Boolean { offX -= dx / zoom; offY -= dy / zoom; invalidate(); return true }
        override fun onSingleTapUp(e: MotionEvent): Boolean { hit(e.x, e.y)?.let { onOpen(it) }; return true }
        override fun onDown(e: MotionEvent) = true
    })

    init { layout() }

    /** Fruchterman-Reingold, a fixed number of rounds (same idea as the PC's Brain page). */
    private fun layout() {
        val n = nodes.size
        if (n == 0) return
        val rnd = java.util.Random(42)
        nodes.forEach { pos[it.id] = floatArrayOf((rnd.nextFloat() * 2 - 1) * 300f, (rnd.nextFloat() * 2 - 1) * 300f) }
        val k = sqrt(360000f / n) * 0.9f
        var temp = 120f
        val list = nodes.map { it.id }
        repeat(if (n < 150) 160 else 80) {
            val disp = HashMap<String, FloatArray>().apply { list.forEach { put(it, floatArrayOf(0f, 0f)) } }
            for (a in 0 until n) for (b in a + 1 until n) {
                val pa = pos[list[a]]!!; val pb = pos[list[b]]!!
                val dx = pa[0] - pb[0]; val dy = pa[1] - pb[1]
                val d = max(hypot(dx, dy), 0.01f); val f = k * k / d
                disp[list[a]]!![0] += dx / d * f; disp[list[a]]!![1] += dy / d * f
                disp[list[b]]!![0] -= dx / d * f; disp[list[b]]!![1] -= dy / d * f
            }
            for ((a, b) in edges) {
                val pa = pos[a]!!; val pb = pos[b]!!
                val dx = pa[0] - pb[0]; val dy = pa[1] - pb[1]
                val d = max(hypot(dx, dy), 0.01f); val f = d * d / k
                disp[a]!![0] -= dx / d * f; disp[a]!![1] -= dy / d * f
                disp[b]!![0] += dx / d * f; disp[b]!![1] += dy / d * f
            }
            for (id in list) {
                val d0 = disp[id]!!; val p = pos[id]!!
                val d = max(hypot(d0[0], d0[1]), 0.01f)
                p[0] += d0[0] / d * min(d, temp) - p[0] * 0.01f
                p[1] += d0[1] / d * min(d, temp) - p[1] * 0.01f
            }
            temp = max(2f, temp * 0.95f)
        }
    }

    private fun sx(x: Float) = width / 2f + (x + offX) * zoom * ui.density * 0.45f
    private fun sy(y: Float) = height / 2f + (y + offY) * zoom * ui.density * 0.45f
    private fun radius(n: Vault.GraphNode) = ui.dpf(5f + min(10, 2 * n.degree).toFloat()) * max(0.7f, zoom)

    private fun hit(x: Float, y: Float): String? = nodes.lastOrNull { n -> pos[n.id]?.let { p -> hypot(sx(p[0]) - x, sy(p[1]) - y) <= radius(n) + ui.dpf(10f) } == true }?.id

    override fun onDraw(c: Canvas) {
        super.onDraw(c)
        if (nodes.isEmpty()) { label.color = ui.pal.muted; c.drawText(context.getString(R.string.brain_empty_title), width / 2f, height / 2f, label); return }
        for ((a, b) in edges) { val pa = pos[a]!!; val pb = pos[b]!!; c.drawLine(sx(pa[0]), sy(pa[1]), sx(pb[0]), sy(pb[1]), line) }
        for (n in nodes) {
            val p = pos[n.id] ?: continue
            val r = radius(n)
            dot.color = Color.parseColor(TYPE_COLORS[n.type] ?: "#9CA3B0")
            c.drawCircle(sx(p[0]), sy(p[1]), r, dot)
            c.drawCircle(sx(p[0]), sy(p[1]), r, ring)
            if (zoom >= 0.8f || n.degree >= 2) { label.color = ui.pal.text; c.drawText(n.title.take(24), sx(p[0]), sy(p[1]) + r + ui.dpf(13f), label) }
        }
    }

    @SuppressLint("ClickableViewAccessibility")
    override fun onTouchEvent(e: MotionEvent): Boolean {
        scaler.onTouchEvent(e)
        if (!scaler.isInProgress) gestures.onTouchEvent(e)
        return true
    }
}
