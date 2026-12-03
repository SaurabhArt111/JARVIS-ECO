package com.jarvis.assistant.ui.kit

import android.content.Context
import android.content.res.Configuration
import android.graphics.Color
import com.jarvis.core.settings.Keys
import com.jarvis.core.settings.Settings

/** Colour tokens for one theme (light or dark) + accent. Values come from the desktop JARVIS palette (Frontend/GUI/theme.py). */
class Palette(
    val dark: Boolean,
    val bg: Int, val bg2: Int, val panel: Int, val panel2: Int, val border: Int, val hover: Int,
    val text: Int, val muted: Int, val ok: Int, val warn: Int, val err: Int,
    val accent: Int, val accent2: Int, val user: Int, val onAccent: Int,
)

object Themes {
    /** name -> (dark-mode accent, light-mode accent, secondary) */
    val ACCENTS: Map<String, Triple<String, String, String>> = linkedMapOf(
        "Cyan" to Triple("#22D3EE", "#0891B2", "#4C9BFF"),
        "Blue" to Triple("#4C9BFF", "#0A6CFF", "#8B7BFF"),
        "Indigo" to Triple("#8E8CFF", "#5856D6", "#FF6AD5"),
        "Teal" to Triple("#3CCFD0", "#0E9AA7", "#4C9BFF"),
        "Green" to Triple("#4ADE80", "#1F9D55", "#3CCFD0"),
        "Orange" to Triple("#FFA73C", "#E4780A", "#FF5C7A"),
        "Pink" to Triple("#FF6B9A", "#E0306A", "#B07CFF"),
        "Graphite" to Triple("#A8B0BF", "#4B5563", "#8B7BFF"),
    )
    val MODES = listOf("System", "Light", "Dark")
    /** Vertical gradient behind every screen (dark: night sky with a faint accent glow at the top). */
    fun backdrop(p: Palette): android.graphics.drawable.GradientDrawable = android.graphics.drawable.GradientDrawable(
        android.graphics.drawable.GradientDrawable.Orientation.TOP_BOTTOM,
        if (p.dark) intArrayOf(mix(p.bg, p.accent, 0.10f), p.bg, p.bg) else intArrayOf(mix(p.bg, p.accent, 0.06f), p.bg, p.bg),
    )
    val SIZES = linkedMapOf("Small" to 0.9f, "Medium" to 1.0f, "Large" to 1.15f)

    fun isDark(ctx: Context, settings: Settings): Boolean = when (settings.get(Keys.THEME_MODE, "System")) {
        "Dark" -> true
        "Light" -> false
        else -> (ctx.resources.configuration.uiMode and Configuration.UI_MODE_NIGHT_MASK) == Configuration.UI_MODE_NIGHT_YES
    }

    fun fontScale(settings: Settings): Float = SIZES[settings.get(Keys.FONT_SIZE, "Medium")] ?: 1f

    private fun c(hex: String) = Color.parseColor(hex)

    fun mix(a: Int, b: Int, t: Float): Int = Color.rgb(
        (Color.red(a) + (Color.red(b) - Color.red(a)) * t).toInt(), (Color.green(a) + (Color.green(b) - Color.green(a)) * t).toInt(),
        (Color.blue(a) + (Color.blue(b) - Color.blue(a)) * t).toInt(),
    )

    /**
     * "Arc" design (v1.0): a deep navy night with glass panels and a glowing accent in dark mode; soft daylight greys in light mode.
     * The same token names as before, so every screen picks the new look up.
     */
    fun palette(ctx: Context, settings: Settings): Palette {
        val dark = isDark(ctx, settings)
        val (d, l, a2) = ACCENTS[settings.get(Keys.ACCENT, "Cyan")] ?: ACCENTS.getValue("Cyan")
        val accent = c(if (dark) d else l)
        return if (dark) {
            val panel = c("#101727")
            Palette(true, bg = c("#060A14"), bg2 = c("#0A1020"), panel = panel, panel2 = c("#16203A"), border = c("#1F2B45"), hover = c("#1A2440"),
                text = c("#EAF1FF"), muted = c("#8A97B4"), ok = c("#3BE3A0"), warn = c("#FFC15E"), err = c("#FF6B7D"),
                accent = accent, accent2 = c(a2), user = mix(panel, accent, 0.30f), onAccent = c("#03131C"))
        } else {
            val panel = c("#FFFFFF")
            Palette(false, bg = c("#F2F5FB"), bg2 = c("#E9EEF7"), panel = panel, panel2 = c("#F5F7FC"), border = c("#DCE3EF"), hover = c("#EEF2F9"),
                text = c("#0D1426"), muted = c("#5E6B85"), ok = c("#13A06A"), warn = c("#C77A0C"), err = c("#D63C50"),
                accent = accent, accent2 = c(a2), user = mix(panel, accent, 0.14f), onAccent = Color.WHITE)
        }
    }

    fun withAlpha(color: Int, alpha: Int): Int = Color.argb(alpha.coerceIn(0, 255), Color.red(color), Color.green(color), Color.blue(color))
}
