# -*- coding: utf-8 -*-
"""COMMANDS page: everything Jarvis can do, searchable, with what each command needs, your pinned favourites and your recent commands.

Click a card to run it (or say it out loud - they all work by voice and by typing). The star pins a command to the top;
"Recent" remembers what you ran. Jarvis is one AI that understands ordinary sentences, so these are examples, not exact phrases -
"can you make Chrome and Edge sit next to each other" works as well as the card's wording.
"""
from PyQt5.QtCore import QSize, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QPainter, QPen
from PyQt5.QtWidgets import (QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton, QScrollArea, QVBoxLayout, QWidget)

from Backend.core import Prefs
from Frontend.GUI import icons, theme
from Frontend.GUI.flow import FlowLayout

# tags: AI = needs the chat AI; WIN = Windows PC control; NET = internet. (No tag = works offline too.)
CATALOG = [
    ("Apps & windows", "layout", [
        ("Open Chrome", "Opens any installed app, website or file.", ""),
        ("Open YouTube on Brave", "Opens a site inside the browser you name.", "NET"),
        ("Put Chrome and Edge side by side", "Snaps two apps left and right on the same display.", "WIN"),
        ("What's on my display?", "Lists your open windows and which display each is on.", "WIN"),
        ("Switch to Spotify", "Brings an app's window to the front.", "WIN"),
        ("Minimize Notepad", "Also: maximize, restore, show the desktop.", "WIN"),
        ("Close Notepad", "Asks politely, so you are still asked to save. Terminals and system windows are never closed.", "WIN"),
        ("Snap VS Code to the left", "Left, right, top, bottom, corners, centre or full.", "WIN"),
    ]),
    ("Multiple displays", "monitor", [
        ("Move Chrome to display 2", "Sends a window to another monitor, keeping its size.", "WIN"),
        ("List my displays", "Resolution, position and which one is main.", "WIN"),
        ("Put Spotify on the right half of display 2", "Moves and snaps in one go.", "WIN"),
        ("Next desktop", "Switches virtual desktops.", "WIN"),
    ]),
    ("Music & media", "music", [
        ("Which song is playing?", "Tells you the title, artist and app - from Spotify, YouTube, Apple Music, VLC and more.", "WIN"),
        ("Play lofi beats", "Finds and plays it (pauses what was playing).", "NET"),
        ("Pause the music", "Also: resume, next, previous.", "WIN"),
        ("Next track", "Skips on whatever is playing.", "WIN"),
        ("Show the music player", "Opens the player widget on the island.", "WIN"),
    ]),
    ("Reminders & alarms", "bell", [
        ("Remind me to call mom at 5 pm", "Natural times: tomorrow at 7, in 30 minutes, Friday 9 am.", ""),
        ("What are my reminders?", "Shows them on the island's calendar widget.", ""),
        ("Is there any reminder at 3:30 pm today?", "Checks a specific time and answers yes or no.", "AI"),
        ("Reschedule it to 6 pm", "Moves the one we just talked about.", ""),
        ("Mark the reminder as done", "Or cancel it - nothing is ever erased.", ""),
        ("Set an alarm for 6:30 am", "Alarms are reminders that speak.", ""),
    ]),
    ("Notes & writing", "file-text", [
        ("Make a note buy milk", "Saved with the time, searchable later.", ""),
        ("What's on my notes?", "Your newest notes, or search by topic.", ""),
        ("Add butter to the last note", "Appends - the old wording is kept in its history.", ""),
        ("Make that note a reminder for 3 pm", "Links a note and a reminder.", ""),
        ("Write an email asking my manager for leave", "Writes it, then saves it as a document and opens it.", "AI"),
        ("Write a short essay about the moon and save it", "Long text goes to a file, not the chat.", "AI"),
    ]),
    ("Timers & maths", "clock", [
        ("Set a timer for 10 minutes", "Counts down on the island and speaks when done.", ""),
        ("How long is left on the timer?", "Also: stop the timer.", ""),
        ("What's 15% of 240?", "Exact arithmetic, never guessed.", ""),
        ("What time is it?", "Also the date.", ""),
    ]),
    ("PC & system", "sliders", [
        ("Tell me about my PC", "CPU, memory, GPU, network and disk on the hardware-monitor widget.", "WIN"),
        ("How's my system?", "A quick health read-out.", "WIN"),
        ("Set the volume to 40", "Also: volume up / down, mute, unmute.", "WIN"),
        ("Brightness down", "Laptop and most monitors.", "WIN"),
        ("Lock my PC", "Locks the session (no data is touched).", "WIN"),
        ("How's my battery?", "Level and whether it is charging.", "WIN"),
        ("Check my internet connection", "Tests that the web is reachable.", "NET"),
    ]),
    ("Screenshots & files", "camera", [
        ("Take a screenshot", "Saved to Pictures, shown in the chat.", "WIN"),
        ("Screenshot of display 2", "Or of this window.", "WIN"),
        ("Take a snip", "Opens Windows' snipping tool.", "WIN"),
        ("Open the downloads folder", "Also documents, pictures, desktop, music.", "WIN"),
        ("What's on my clipboard?", "Reads the text you last copied.", "WIN"),
    ]),
    ("Web & answers", "globe", [
        ("What's the weather?", "Shown on the weather widget.", "NET"),
        ("Who won the match last night?", "Searches the web, then answers in one go.", "AI NET"),
        ("Search for python tutorials", "Opens the results in your browser.", "NET"),
        ("Explain quantum computing simply", "Ordinary conversation, with memory of what we said.", "AI"),
        ("Tell me a joke", "Because why not.", "AI"),
    ]),
    ("Pictures", "image", [
        ("Generate an image of a lion in space", "Best available model; a dot-matrix animation plays, then the picture appears.", "AI NET"),
        ("Make a cinematic photo of a rainy Tokyo street, 3 variations", "Style words, shapes and counts are understood.", "AI NET"),
        ("Draw a wide watercolor of a mountain lake", "Wide, tall or square.", "AI NET"),
    ]),
    ("Messages & calls", "message-circle", [
        ("Start a Google Meet", "Opens a fresh meeting you can share.", "NET"),
        ("Open a Zoom meeting", "Or Teams, Skype.", "NET"),
        ("Send a WhatsApp message to Mom saying I'll be late", "Uses WhatsApp Desktop; don't touch the keyboard while it types.", "WIN AI"),
        ("Type hello world", "Types into the window in front (never into terminals).", "WIN"),
        ("Scroll down", "Scrolls the window in front.", "WIN"),
    ]),
    ("Several things at once", "layers", [
        ("Open Spotify, set the volume to 30 and remind me at 5 pm to stretch", "One sentence, many actions - they run in order.", "AI"),
        ("Put Chrome and Edge side by side and tell me about black holes", "Does the windows, then answers the question.", "AI WIN"),
        ("What's on my display and what's the weather?", "Questions and actions can be mixed.", "AI WIN NET"),
    ]),
    ("Jarvis itself", "settings", [
        ("Mute your voice", "Silences spoken replies. Also: unmute, or the speaker button on the island.", ""),
        ("Turn off the microphone", "Also: turn it on.", ""),
        ("Open the settings page", "Also: chat, customize, commands, displays.", ""),
        ("Switch to local AI", "Auto, cloud or local (private, offline).", ""),
        ("Show my reminders on the island", "Any widget: music, reminders, system, weather.", ""),
    ]),
]
TAGS = {"AI": ("AI", "Understood by the chat AI (needs an AI key or local model)"), "WIN": ("Windows", "Controls this Windows PC"),
        "NET": ("Internet", "Needs an internet connection")}


def _all():
    out = []
    for cat, ic, cmds in CATALOG:
        for text, desc, tags in cmds:
            out.append((cat, ic, text, desc, tags.split()))
    return out


class _Pin(QPushButton):
    def __init__(self, on):
        super().__init__()
        self.setCheckable(True)
        self.setChecked(on)
        self.setFixedSize(28, 28)
        self.setCursor(Qt.PointingHandCursor)
        self.setIconSize(QSize(16, 16))
        self.toggled.connect(self._icon)
        self.setStyleSheet("QPushButton{border:none; background:transparent;} QPushButton:hover{background:rgba(127,127,127,40); border-radius:14px;}")
        self._icon(on)

    def _icon(self, on):
        self.setIcon(icons.icon("star", theme.C["warn"] if on else theme.C["muted"], 16))
        self.setToolTip("Unpin\nRemove it from the top of the page." if on else "Pin\nKeep this command at the top of the page.")


class CommandCard(QFrame):
    run = pyqtSignal(str)
    pinned = pyqtSignal(str, bool)

    def __init__(self, cat, ic, text, desc, tags, is_pinned):
        super().__init__()
        self.text, self.cat = text, cat
        self.setFixedWidth(318)
        self.setObjectName("cmdcard")
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(f"Run this\nSends “{text}” as a command - or just say it.")
        v = QVBoxLayout(self)
        v.setContentsMargins(14, 12, 10, 12)
        v.setSpacing(6)
        top = QHBoxLayout()
        top.setSpacing(8)
        chip = QLabel()
        chip.setFixedSize(26, 26)
        chip.setAlignment(Qt.AlignCenter)
        c = QColor(theme.C["accent"])
        chip.setStyleSheet(f"background: rgba({c.red()},{c.green()},{c.blue()},34); border-radius: 13px;")
        chip.setPixmap(icons.pixmap(ic if icons.exists(ic) else "zap", theme.C["accent"], 15))
        cap = QLabel(cat)
        cap.setProperty("role", "muted")
        cap.setFont(theme.font(8.5, True))
        top.addWidget(chip)
        top.addWidget(cap, 1)
        self.pin = _Pin(is_pinned)
        self.pin.toggled.connect(lambda on: self.pinned.emit(text, on))
        top.addWidget(self.pin)
        v.addLayout(top)
        t = QLabel(f"“{text}”")
        t.setWordWrap(True)
        t.setFont(theme.font(10.5, True))
        t.setStyleSheet("background:transparent;")
        v.addWidget(t)
        d = QLabel(desc)
        d.setWordWrap(True)
        d.setProperty("role", "muted")
        d.setFont(theme.font(9))
        v.addWidget(d)
        if tags:
            row = QHBoxLayout()
            row.setSpacing(5)
            for tg in tags:
                name, tip = TAGS.get(tg, (tg, ""))
                l = QLabel(name)
                l.setToolTip(tip)
                l.setFont(theme.font(8, True))
                l.setStyleSheet(f"color:{theme.C['muted']}; background:{theme.C['bg2']}; border:1px solid {theme.C['border']}; border-radius:8px; padding:1px 7px;")
                row.addWidget(l)
            row.addStretch(1)
            v.addLayout(row)
        self._style(False)

    def _style(self, hover):
        C = theme.C
        self.setStyleSheet(f"QFrame#cmdcard{{background:{C['panel']}; border:1px solid {C['accent'] if hover else C['border']}; border-radius:16px;}}"
                           f"QLabel{{background:transparent; border:none;}}")

    def enterEvent(self, e):
        self._style(True)
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._style(False)
        super().leaveEvent(e)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self.rect().contains(e.pos()) and not self.pin.geometry().contains(e.pos()):
            self.run.emit(self.text)
        super().mouseReleaseEvent(e)


class SkillsPage(QWidget):
    commandRequested = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._items = _all()
        self._cat = "All"
        self._query = ""
        root = QHBoxLayout(self)
        root.setContentsMargins(26, 22, 26, 22)
        root.setSpacing(22)

        # ---- left: categories
        left = QVBoxLayout()
        left.setSpacing(6)
        t = QLabel("Commands")
        t.setProperty("role", "h1")
        left.addWidget(t)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search commands…")
        self.search.setClearButtonEnabled(True)
        self.search.addAction(icons.icon("search", theme.C["muted"], 15), QLineEdit.LeadingPosition)
        self.search.setToolTip("Search\nType what you want to do: “music”, “timer”, “screenshot”, “display”…")
        self.search.textChanged.connect(self._searched)
        left.addWidget(self.search)
        self.navs = {}
        names = [("All", "grid"), ("Pinned", "star"), ("Recent", "clock"), ("My skills", "code")] + [(c, ic) for c, ic, _ in CATALOG]
        for name, ic in names:
            b = QPushButton()
            b.setCursor(Qt.PointingHandCursor)
            b.setIconSize(QSize(17, 17))
            b.clicked.connect(lambda _=False, n=name: self._select(n))
            left.addWidget(b)
            self.navs[name] = (b, ic)
        left.addStretch(1)
        lw = QWidget()
        lw.setLayout(left)
        lw.setFixedWidth(228)
        root.addWidget(lw)

        # ---- right: try-it box + cards
        right = QVBoxLayout()
        right.setSpacing(12)
        sub = QLabel("Click a card to run it - or say it out loud. These are examples: Jarvis understands ordinary sentences, so use your own words.")
        sub.setProperty("role", "muted")
        sub.setWordWrap(True)
        right.addWidget(sub)
        tr = QHBoxLayout()
        self.own = QLineEdit()
        self.own.setPlaceholderText("Try your own command or question…")
        self.own.returnPressed.connect(self._run_own)
        go = QPushButton("Run")
        go.setProperty("kind", "primary")
        go.setCursor(Qt.PointingHandCursor)
        go.setToolTip("Run\nSend what you typed to Jarvis.")
        go.clicked.connect(self._run_own)
        tr.addWidget(self.own, 1)
        tr.addWidget(go)
        right.addLayout(tr)
        self.status = QLabel("")
        self.status.setProperty("role", "muted")
        self.status.setFont(theme.font(9))
        right.addWidget(self.status)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.host = QWidget()
        self.host.setObjectName("scrollhost"); self.host.setStyleSheet("QWidget#scrollhost{background:transparent;}")
        self.flow = FlowLayout(self.host, 0, 14)
        self.host.setLayout(self.flow)
        self.scroll.setWidget(self.host)
        right.addWidget(self.scroll, 1)
        rw = QWidget()
        rw.setLayout(right)
        root.addWidget(rw, 1)
        self._select("All")

    # ------------------------------------------------------------------ data
    @staticmethod
    def _pinned():
        v = Prefs.get("commands.pinned", [])
        return [x for x in v if isinstance(x, str)] if isinstance(v, list) else []

    @staticmethod
    def _recent():
        v = Prefs.get("commands.recent", [])
        return [x for x in v if isinstance(x, str)] if isinstance(v, list) else []

    def _remember(self, text):
        r = [x for x in self._recent() if x.lower() != text.lower()]
        r.insert(0, text)
        Prefs.set("commands.recent", r[:12])

    # ------------------------------------------------------------------ actions
    def _run(self, text):
        self._remember(text)
        self.status.setText(f"Sent: “{text}”")
        self.commandRequested.emit(text)
        self._counts()

    def _run_own(self):
        t = self.own.text().strip()
        if t:
            self.own.clear()
            self._run(t)

    def _pin(self, text, on):
        p = [x for x in self._pinned() if x != text]
        if on:
            p.insert(0, text)
        Prefs.set("commands.pinned", p)
        self._counts()
        if self._cat == "Pinned":
            self._render()

    def _searched(self, q):
        self._query = q.strip().lower()
        self._render()

    def _select(self, name):
        self._cat = name
        self._counts()
        self._render()

    # ------------------------------------------------------------------ view
    def _counts(self):
        pinned, recent = self._pinned(), self._recent()
        for name, (b, ic) in self.navs.items():
            n = {"All": len(self._items), "Pinned": len(pinned), "Recent": len(recent), "My skills": self._skill_count()}.get(name, sum(1 for it in self._items if it[0] == name))
            on = name == self._cat
            b.setText("  " + name.replace("&", "&&"))                 # (a single & would be read as a keyboard mnemonic)
            b.setIcon(icons.icon(ic if icons.exists(ic) else "zap", theme.C["accent"] if on else theme.C["muted"], 17))
            b.setToolTip(f"{name}\n{n} command{'s' if n != 1 else ''}")
            b.setStyleSheet(f"QPushButton{{text-align:left; border:none; border-radius:10px; padding:8px 12px; font-weight:{600 if on else 400};"
                            f"background:{theme.C['hover'] if on else 'transparent'}; color:{theme.C['accent'] if on else theme.C['text']};}}"
                            f"QPushButton:hover{{background:{theme.C['hover']};}}")

    def _visible(self):
        pinned, recent = self._pinned(), self._recent()
        by_text = {it[2].lower(): it for it in self._items}
        if self._cat == "Pinned":
            items = [by_text.get(t.lower()) or ("Your commands", "star", t, "A command you typed and pinned.", []) for t in pinned]
        elif self._cat == "Recent":
            items = [by_text.get(t.lower()) or ("Recent", "clock", t, "You ran this recently.", []) for t in recent]
        elif self._cat == "All":
            first = [by_text[t.lower()] for t in pinned if t.lower() in by_text]               # pinned float to the top of "All"
            items = first + [it for it in self._items if it not in first]
        else:
            items = [it for it in self._items if it[0] == self._cat]
        if self._query:                                     # a search always looks at every command, whatever category is selected
            q = self._query
            extra = [("Your commands", "star", t, "A command you ran or pinned.", []) for t in pinned + recent if t.lower() not in by_text]
            items = [it for it in self._items + extra if q in it[2].lower() or q in it[3].lower() or q in it[0].lower()]
        return items

    # ------------------------------------------------------------------ v5.9.1: skills Jarvis wrote itself
    @staticmethod
    def _skill_count():
        try:
            from Backend.ai import SkillMaker
            return len(SkillMaker.list_skills())
        except Exception:
            return 0

    def _skill_card(self, sk):
        from Backend.ai import SkillMaker as SM
        from PyQt5.QtWidgets import QPlainTextEdit
        f = QFrame()
        f.setObjectName("skillcard")
        f.setStyleSheet(f"QFrame#skillcard{{background:{theme.C['panel']}; border:1px solid {theme.C['border']}; border-radius:14px;}}")
        f.setMinimumWidth(560)
        v = QVBoxLayout(f)
        v.setContentsMargins(16, 14, 16, 14)
        v.setSpacing(8)
        top = QHBoxLayout()
        name = QLabel(sk["name"]); name.setFont(theme.font(12, True))
        ok = bool(sk.get("approved"))
        pill = QLabel(" ready " if ok else " waiting for your approval ")
        pill.setStyleSheet(f"color:{'#3fb950' if ok else '#d29922'}; border:1px solid {'#3fb950' if ok else '#d29922'}; border-radius:9px; padding:1px 6px;")
        top.addWidget(name); top.addWidget(pill); top.addStretch(1)
        runs = QLabel(f"{sk.get('runs', 0)} run(s)"); runs.setProperty("role", "muted"); top.addWidget(runs)
        v.addLayout(top)
        d = QLabel(sk.get("description", "")); d.setWordWrap(True); v.addWidget(d)
        if sk.get("examples"):
            ex = QLabel("Say: " + "  ·  ".join(f"“{e}”" for e in sk["examples"][:3])); ex.setProperty("role", "muted"); ex.setWordWrap(True); v.addWidget(ex)
        code = QPlainTextEdit(sk.get("code", "")); code.setReadOnly(True); code.setFont(theme.font(9)); code.setMinimumHeight(160)
        code.setStyleSheet(f"QPlainTextEdit{{font-family:Consolas,monospace; background:{theme.C['bg']}; border-radius:8px;}}")
        code.setVisible(not ok)                                   # unapproved: the code is open, so it is read before approving
        v.addWidget(code)
        problems = SM.check(sk.get("code", ""))
        if problems:
            warn = QLabel("Safety check: " + "; ".join(problems)); warn.setStyleSheet("color:#f85149;"); warn.setWordWrap(True); v.addWidget(warn)
        row = QHBoxLayout()

        def btn(text, kind, fn):
            b = QPushButton(text); b.setProperty("kind", kind); b.setCursor(Qt.PointingHandCursor); b.clicked.connect(fn); row.addWidget(b); return b

        def approve():
            try:
                SM.approve(sk["name"], not ok); self.status.setText(f"{sk['name']}: {'approved' if not ok else 'approval taken back'}.")
            except SM.SkillError as e:
                self.status.setText(str(e))
            self._counts(); self._render()

        def run():
            from PyQt5.QtWidgets import QInputDialog
            args = {}
            for a, desc in (sk.get("args") or {}).items():
                val, okd = QInputDialog.getText(self, sk["name"], f"{a}: {desc}")
                if not okd:
                    return
                args[a] = val
            r = SM.run(sk["name"], args)
            self.status.setText(("✓ " if r["ok"] else "✗ ") + r["text"][:300])

        def delete():
            from PyQt5.QtWidgets import QMessageBox
            if QMessageBox.question(self, "Delete skill", f"Delete the skill {sk['name']}?") == QMessageBox.Yes:
                SM.delete(sk["name"]); self._counts(); self._render()

        btn("Take approval back" if ok else "Approve", "ghost" if ok else "primary", approve).setEnabled(ok or not problems)
        if ok:
            btn("Run", "ghost", run)
            btn("Show code", "ghost", lambda: code.setVisible(not code.isVisible()))
        btn("Delete", "ghost", delete)
        row.addStretch(1)
        v.addLayout(row)
        return f

    def _render_skills(self):
        try:
            from Backend.ai import SkillMaker as SM
            rows = SM.list_skills()
        except Exception as e:
            rows = []
            self.status.setText(f"Skills unavailable: {e}")
        intro = QLabel("Skills Jarvis wrote for things it couldn't do yet - ask “make a skill that converts currencies”, or type it below. "
                       "A new skill never runs until you've read its code here and pressed Approve. Approved skills run in a separate process, "
                       "can't touch your files and stop after 20 seconds.")
        intro.setWordWrap(True); intro.setProperty("role", "muted"); intro.setMinimumWidth(560)
        self.flow.addWidget(intro)
        mk = QWidget(); mk.setMinimumWidth(560)
        h = QHBoxLayout(mk); h.setContentsMargins(0, 0, 0, 0)
        ask = QLineEdit(); ask.setPlaceholderText("Describe a new skill, e.g. convert Indian rupees to US dollars with today's rate")
        go = QPushButton("Make skill"); go.setProperty("kind", "primary"); go.setCursor(Qt.PointingHandCursor)

        def make():
            t = ask.text().strip()
            if t:
                self._run("make a skill: " + t)
                self.status.setText("Jarvis is writing it - it appears here in a moment for you to review.")
        go.clicked.connect(make); ask.returnPressed.connect(make)
        h.addWidget(ask, 1); h.addWidget(go)
        self.flow.addWidget(mk)
        for sk in rows:
            self.flow.addWidget(self._skill_card(sk))
        if not rows:
            l = QLabel("No skills yet."); l.setProperty("role", "muted"); self.flow.addWidget(l)

    def _render(self):
        while self.flow.count():
            it = self.flow.takeAt(0)
            w = it.widget()
            if w is not None:
                from Frontend.GUI.widgets import discard
                discard(w)
        if self._cat == "My skills" and not self._query:
            self._render_skills()
            self.host.updateGeometry()
            return
        items = self._visible()
        pinned = {t.lower() for t in self._pinned()}
        for cat, ic, text, desc, tags in items:
            card = CommandCard(cat, ic, text, desc, tags, text.lower() in pinned)
            card.run.connect(self._run)
            card.pinned.connect(self._pin)
            self.flow.addWidget(card)
        if not items:
            msg = {"Pinned": "Nothing pinned yet - press the star on any command.", "Recent": "Commands you run will show up here."}.get(self._cat, "No command matches that. Try different words - or just type it above and run it.")
            l = QLabel(msg)
            l.setProperty("role", "muted")
            l.setWordWrap(True)
            l.setContentsMargins(6, 14, 6, 6)
            self.flow.addWidget(l)
        self.host.updateGeometry()
