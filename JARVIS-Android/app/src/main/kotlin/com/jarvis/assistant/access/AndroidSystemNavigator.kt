package com.jarvis.assistant.access

import android.accessibilityservice.AccessibilityService
import com.jarvis.assistant.ui.kit.MainThread
import com.jarvis.core.model.Requirement
import com.jarvis.core.ports.ActionResult
import com.jarvis.core.ports.GlobalAction
import com.jarvis.core.ports.SystemNavigator
import com.jarvis.core.settings.Keys
import com.jarvis.core.settings.Settings
import com.jarvis.core.util.JarvisLog
import kotlinx.coroutines.withContext

/**
 * [SystemNavigator] through the accessibility service's global actions. Android returns only "the request was accepted", never whether the screen then changed, so
 * a successful result says what was asked and is not marked verified.
 */
class AndroidSystemNavigator(
    private val settings: Settings,
    private val service: () -> AccessibilityService?,
    private val log: JarvisLog = JarvisLog.None,
) : SystemNavigator {

    private fun code(a: GlobalAction): Int = when (a) {
        GlobalAction.HOME -> AccessibilityService.GLOBAL_ACTION_HOME
        GlobalAction.BACK -> AccessibilityService.GLOBAL_ACTION_BACK
        GlobalAction.RECENTS -> AccessibilityService.GLOBAL_ACTION_RECENTS
        GlobalAction.NOTIFICATIONS -> AccessibilityService.GLOBAL_ACTION_NOTIFICATIONS
        GlobalAction.QUICK_SETTINGS -> AccessibilityService.GLOBAL_ACTION_QUICK_SETTINGS
        GlobalAction.LOCK_SCREEN -> AccessibilityService.GLOBAL_ACTION_LOCK_SCREEN
        GlobalAction.SCREENSHOT -> AccessibilityService.GLOBAL_ACTION_TAKE_SCREENSHOT
        GlobalAction.POWER_DIALOG -> AccessibilityService.GLOBAL_ACTION_POWER_DIALOG
    }

    private fun words(a: GlobalAction) = when (a) {
        GlobalAction.HOME -> "go to the home screen"
        GlobalAction.BACK -> "go back"
        GlobalAction.RECENTS -> "open recent apps"
        GlobalAction.NOTIFICATIONS -> "open the notification shade"
        GlobalAction.QUICK_SETTINGS -> "open quick settings"
        GlobalAction.LOCK_SCREEN -> "lock the screen"
        GlobalAction.SCREENSHOT -> "take a screenshot"
        GlobalAction.POWER_DIALOG -> "show the power menu"
    }

    override suspend fun clearRecents(): ActionResult {
        val open = perform(GlobalAction.RECENTS)
        if (!open.ok) return open
        val svc = service() ?: return open
        // the button differs per phone: text "Clear all" / "Close all" (Pixel, Samsung, OnePlus), an icon with that description, or an id like
        // clear_all / clearAnimView (MIUI). Try for ~2.5 s while the recents screen animates in.
        val words = listOf("clear all", "close all", "clear", "remove all", "dismiss all", "全部清除")
        val ids = listOf("clear_all", "clearAnimView", "clear_button", "clear_recents", "recents_clear", "memory_and_clear_all")
        repeat(10) {
            kotlinx.coroutines.delay(250)
            val clicked = withContext(MainThread) {
                val roots = try { svc.windows.mapNotNull { it.root } } catch (_: Exception) { emptyList() } + listOfNotNull(svc.rootInActiveWindow)
                for (root in roots) {
                    val stack = ArrayDeque<android.view.accessibility.AccessibilityNodeInfo>().apply { add(root) }
                    var seen = 0
                    while (stack.isNotEmpty() && seen < 600) {
                        val n = stack.removeFirst(); seen++
                        val label = ((n.text ?: "").toString() + " " + (n.contentDescription ?: "").toString()).trim().lowercase()
                        val id = n.viewIdResourceName.orEmpty()
                        if ((label.isNotEmpty() && words.any { label == it || label.startsWith("$it ") }) || ids.any { id.endsWith("/$it") || id.contains(it, true) }) {
                            var t: android.view.accessibility.AccessibilityNodeInfo? = n
                            while (t != null && !t.isClickable) t = t.parent
                            if (t != null && t.performAction(android.view.accessibility.AccessibilityNodeInfo.ACTION_CLICK)) return@withContext true
                        }
                        for (i in 0 until n.childCount) n.getChild(i)?.let { stack.add(it) }
                    }
                }
                false
            }
            if (clicked) return ActionResult.ok("Cleared your recent apps. Apps you locked in recents stay open.", verified = false)
        }
        return ActionResult.fail("I opened recent apps but couldn't find a “Clear all” button on this phone - tap it yourself, or swipe the apps away.")
    }

    override suspend fun perform(action: GlobalAction): ActionResult {
        if (!settings.flag(Keys.ACCESSIBILITY_ACTIONS, false))
            return ActionResult.fail("The accessibility shortcuts are switched off in JARVIS settings (Settings > Integrations).")
        val svc = service() ?: return ActionResult.fail(
            "The JARVIS accessibility shortcut service isn't running. Turn it on in Android's accessibility settings to let me ${words(action)}.", Requirement.ACCESSIBILITY)
        return try {
            val accepted = withContext(MainThread) { svc.performGlobalAction(code(action)) }
            if (accepted) ActionResult.ok("I asked Android to ${words(action)}. It doesn't confirm the result.", verified = false)
            else ActionResult.fail("Android refused to ${words(action)}. Some phones block this action, for example the screenshot while a secure app is showing.")
        } catch (e: Exception) {
            log.w("Accessibility", "global action failed (${e.javaClass.simpleName})")
            ActionResult.fail("I couldn't ${words(action)}.")
        }
    }
}
