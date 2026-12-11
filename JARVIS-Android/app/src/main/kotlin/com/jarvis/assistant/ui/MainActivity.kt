package com.jarvis.assistant.ui

import android.content.Intent
import android.os.Bundle
import kotlinx.coroutines.launch
import com.jarvis.assistant.R
import com.jarvis.assistant.platform.Intents
import com.jarvis.assistant.ui.chat.ChatScreen
import com.jarvis.assistant.ui.kit.BaseActivity
import com.jarvis.assistant.ui.kit.Dialogs
import com.jarvis.assistant.ui.kit.PageOpener
import com.jarvis.assistant.ui.kit.ScreenHost
import com.jarvis.core.model.Origin

/**
 * The launcher activity: a bottom bar with Chat / Library / Reminders / Settings, and a back stack for the pages opened from them (permissions, capabilities,
 * settings sections). Everything works without the background service or the overlay. Handles notification taps and "open the X screen" requests
 * (EXTRA_OPEN_PAGE), the "tap to resume listening" notification (EXTRA_RESUME_LISTENING) and text shared from other apps (put in the input box, never sent).
 */
class MainActivity : BaseActivity(), PageOpener {
    private lateinit var host: ScreenHost
    private var resumeListening = false

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val tabs = listOf(
            ScreenHost.Tab("home", getString(R.string.ui_tab_home), "home"),
            ScreenHost.Tab("chat", getString(R.string.ui_tab_chat), "message-circle"),
            ScreenHost.Tab("brain", getString(R.string.ui_tab_brain), "database"),
            ScreenHost.Tab("reminders", getString(R.string.ui_tab_reminders), "bell"),
            ScreenHost.Tab("settings", getString(R.string.ui_tab_settings), "settings"),
        )
        host = ScreenHost(this, tabs) { Screens.create(it) }
        setContentView(host.root)
        setBackEnabled(true)
        val saved = savedInstanceState?.getStringArrayList(STACK)
        if (saved == null || !host.restore(saved)) host.openTab("home")
        if (savedInstanceState == null) {
            if (!container.settings.flag(com.jarvis.core.settings.Keys.ONBOARDED, false)) Screens.create("onboarding")?.let { host.push(it) }
            handle(intent)
        }
    }

    override fun onNewIntent(intent: Intent) { super.onNewIntent(intent); setIntent(intent); handle(intent) }

    override fun onSaveInstanceState(outState: Bundle) { super.onSaveInstanceState(outState); outState.putStringArrayList(STACK, host.saveIds()) }

    override fun onResume() {
        super.onResume()
        host.onActivityResumed()
        com.jarvis.assistant.link.LinkService.startIfPaired(this)     // from the visible app: Android allows starting the link service
        // v1.4.2: bring the Dynamic Island back after JARVIS was closed / killed - no more switching it off and on in Settings
        if (container.settings.flag(com.jarvis.core.settings.Keys.ISLAND_ENABLED, false)) try { container.islandSwitch.sync() } catch (_: Exception) { }
        if (container.settings.flag(com.jarvis.core.settings.Keys.LINK_ENABLED, true) && container.linkStore.peers().isNotEmpty()) {
            container.link.start(); container.link.kickNow()           // reconnect even if the system refused or stopped the service
        }
        if (resumeListening) { resumeListening = false; window.decorView.post { startListeningFromForeground() } }
        com.jarvis.assistant.link.PhoneBeacon.acquire(this)
        com.jarvis.assistant.link.PhoneBeacon.foreground = true
        inviteJob = uiScope.launch { com.jarvis.assistant.link.PhoneBeacon.invites.collect { askPair(it) } }
    }

    override fun onThemeOrSizeChanged() { host.rebuild() }

    /** Android only lets the focused app read the clipboard: when JARVIS gets the focus, text copied since last time goes to the PC (if the user wants that). */
    override fun onWindowFocusChanged(hasFocus: Boolean) {
        super.onWindowFocusChanged(hasFocus)
        if (!hasFocus || !container.settings.flag(com.jarvis.core.settings.Keys.LINK_CLIPBOARD_TO_PC, true) || !container.link.connected()) return
        val text = try { getSystemService(android.content.ClipboardManager::class.java)?.primaryClip?.takeIf { it.itemCount > 0 }?.getItemAt(0)?.coerceToText(this)?.toString() } catch (e: Exception) { null }
        if (!text.isNullOrBlank() && text != lastClip) { lastClip = text; container.link.sendClipboard(text) }
    }

    override fun onBackRequested(): Boolean {
        if (host.back()) return true
        // a tab other than Home: go to Home first, like most tabbed apps
        if (host.current?.id != "home") { host.openTab("home"); return true }
        return false
    }

    /** At the root the app goes to the background instead of closing, so a running request or listening session is not interrupted. */
    override fun onBackAtRoot() { moveTaskToBack(true) }

    // ------------------------------------------------------------------------------------------------ intents
    // ---- v1.4.2: "Find my phone" on the PC -> "Pair with <PC>?" here
    private var inviteJob: kotlinx.coroutines.Job? = null
    private val uiScope = kotlinx.coroutines.MainScope()

    private fun askPair(inv: com.jarvis.assistant.link.PhoneBeacon.Invite) {
        com.jarvis.assistant.ui.kit.Dialogs.confirm(this, ui, getString(R.string.pairreq_title, inv.pcName), getString(R.string.pairreq_body, inv.pcName), getString(R.string.pairreq_yes)) {
            uiScope.launch {
                val r = container.link.pair(inv.address, inv.pin)
                com.jarvis.assistant.link.LinkUi.received(this@MainActivity, r.text)
                if (r.ok) { container.link.start(); host.rebuild() }
            }
        }
    }

    override fun onPause() {
        super.onPause()
        com.jarvis.assistant.link.PhoneBeacon.foreground = false
        com.jarvis.assistant.link.PhoneBeacon.release()
        inviteJob?.cancel(); inviteJob = null
    }

    override fun onDestroy() { uiScope.coroutineContext[kotlinx.coroutines.Job]?.cancel(); super.onDestroy() }

    private fun handle(i: Intent?) {
        i ?: return
        i.getStringExtra(com.jarvis.assistant.link.PhoneBeacon.EXTRA_PIN)?.let { pin ->
            val inv = com.jarvis.assistant.link.PhoneBeacon.Invite(i.getStringExtra(com.jarvis.assistant.link.PhoneBeacon.EXTRA_PC).orEmpty(),
                i.getStringExtra(com.jarvis.assistant.link.PhoneBeacon.EXTRA_ADDR).orEmpty(), pin)
            i.removeExtra(com.jarvis.assistant.link.PhoneBeacon.EXTRA_PIN)
            window.decorView.post { askPair(inv) }
            return
        }
        when {
            i.getBooleanExtra(Intents.EXTRA_RESUME_LISTENING, false) -> { i.removeExtra(Intents.EXTRA_RESUME_LISTENING); resumeListening = true }
            i.hasExtra(Intents.EXTRA_OPEN_PAGE) -> { openPage(i.getStringExtra(Intents.EXTRA_OPEN_PAGE).orEmpty()); i.removeExtra(Intents.EXTRA_OPEN_PAGE) }
            i.hasExtra(Intents.EXTRA_REMINDER_ID) -> { openPage("reminders"); i.removeExtra(Intents.EXTRA_REMINDER_ID) }
            i.action == Intent.ACTION_SEND && i.type?.startsWith("text/") == true -> {
                val text = i.getStringExtra(Intent.EXTRA_TEXT)?.take(4000).orEmpty()
                openPage("chat")
                (host.current as? ChatScreen)?.prefill(text)
                i.action = null
            }
        }
    }

    override fun openPage(page: String) {
        val id = Screens.idForPage(page) ?: return
        if (id in Screens.TABS) {
            if (page.lowercase().trim() == "notes") com.jarvis.assistant.ui.reminders.RemindersState.requestNotesTab()
            host.openTab(id)
        } else {
            if (host.current?.id == id) return
            val s = Screens.create(id) ?: return
            host.push(s)
        }
    }

    private fun startListeningFromForeground() {
        val r = container.services.control.setBackgroundListening(true)
        if (!r.ok) Dialogs.message(this, ui, getString(R.string.ui_bg_listening_title), r.message)
    }

    companion object {
        private const val STACK = "stack"
        /** The last clipboard text exchanged with the PC (in either direction), so it is not sent back. */
        @Volatile var lastClip: String? = null
    }
}
