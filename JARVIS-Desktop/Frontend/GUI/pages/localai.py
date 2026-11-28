# -*- coding: utf-8 -*-
"""LOCAL AI & ADD-ONS page: Jarvis' own offline AI and everything it downloads.

  * Status: the AI engine on this PC (processor / graphics card), which models are loaded and how much memory they take
  * Features: switch on offline AI, a smarter conversation model, offline speech recognition, offline wake word - the downloads happen by themselves
  * Models: three choices up to 3B (Quick, installed by itself / Balanced / Smart); pick the offline conversation model, add your own .gguf
  * Components: every download in one list with its size - update or remove each one on its own
"""
import os
import subprocess
import sys
import threading

from PyQt5.QtCore import Qt, QTimer, pyqtSignal
from PyQt5.QtWidgets import (QComboBox, QDialog, QFrame, QHBoxLayout, QLabel, QMenu, QMessageBox, QProgressBar, QPushButton, QScrollArea, QVBoxLayout,
                             QWidget)

from Backend.addons import Components as C
from Backend.core import Config
from Backend.addons import Features
from Backend.ai import LocalLLM as L
from Backend.voice import WhisperLocal as W
from Frontend.GUI import dialogs, icons, theme
from Frontend.GUI.idle import gate
from Frontend.GUI.pages.productivity import EditDialog, _section
from Frontend.GUI.widgets import Card, IconButton, Pill, Switch, clear_layout


def _mb(n_mb):
    return f"{n_mb / 1024:.1f} GB" if n_mb >= 1000 else f"{n_mb} MB"


def _muted(text, size=9.5, wrap=True):
    l = QLabel(text); l.setProperty("role", "muted"); l.setFont(theme.font(size)); l.setWordWrap(wrap); l.setStyleSheet("background:transparent;")
    return l


class CompRow(QFrame):
    """One downloadable thing: title + facts on the left, the right action(s) on the right (Download / progress + Cancel / Installed + Remove ...)."""

    def __init__(self, title, meta, badges=(), parent=None):
        super().__init__(parent)
        self.setObjectName("comp")
        self.setStyleSheet(f"QFrame#comp{{background:{theme.C['panel']}; border:1px solid {theme.C['border']}; border-radius:12px;}}"
                           f"QFrame#comp:hover{{border-color:{theme.C['accent']};}}")
        self.lay = QHBoxLayout(self); self.lay.setContentsMargins(14, 10, 10, 10); self.lay.setSpacing(10)
        col = QVBoxLayout(); col.setSpacing(2); col.setContentsMargins(0, 0, 0, 0)
        head = QHBoxLayout(); head.setSpacing(8)
        t = QLabel(title); t.setFont(theme.font(11, True)); t.setStyleSheet("background:transparent;"); head.addWidget(t)
        for text, key in badges:
            b = QLabel(text); b.setFont(theme.font(8.5, True))
            c = theme.C.get(key, theme.C["muted"])
            b.setStyleSheet(f"color:{c}; background:transparent; border:1px solid {c}; border-radius:8px; padding:0 6px;")
            head.addWidget(b)
        head.addStretch(1)
        col.addLayout(head)
        m = _muted(meta, 9.5); col.addWidget(m)
        self.lay.addLayout(col, 1)
        self.right = QHBoxLayout(); self.right.setSpacing(6); self.lay.addLayout(self.right)
        self.setMinimumHeight(58)

    def button(self, text, fn, kind="ghost", tip=""):
        b = QPushButton(text); b.setProperty("kind", kind); b.setCursor(Qt.PointingHandCursor); b.clicked.connect(lambda _=False: fn())
        if tip:
            b.setToolTip(tip)
        self.right.addWidget(b)
        return b

    def icon_button(self, name, tip, fn, danger=False):
        b = IconButton(name, tip, 17, box=34, danger=danger); b.clicked.connect(lambda _=False: fn()); self.right.addWidget(b)
        return b

    def label(self, text, key="muted"):
        l = QLabel(text); l.setStyleSheet(f"color:{theme.C[key]}; background:transparent;"); l.setFont(theme.font(9.5, True)); self.right.addWidget(l)
        return l

    def progress(self):
        bar = QProgressBar(); bar.setFixedWidth(210); bar.setRange(0, 1000); bar.setTextVisible(False); bar.setFixedHeight(8)
        txt = QLabel(""); txt.setFont(theme.font(9)); txt.setStyleSheet(f"color:{theme.C['muted']}; background:transparent;"); txt.setMinimumWidth(210)
        box = QVBoxLayout(); box.setSpacing(3); box.addWidget(txt); box.addWidget(bar)
        self.right.addLayout(box)
        return bar, txt


class LocalAIPage(QWidget):
    toast = pyqtSignal(str, str, str)
    taskChanged = pyqtSignal(object)
    hwReady = pyqtSignal()
    updatesChecked = pyqtSignal(dict)

    def __init__(self, engine=None, parent=None):
        super().__init__(parent)
        self.engine = engine
        self.bars = {}                 # component id -> (QProgressBar, QLabel) of the rows on screen
        self.updates = {}              # component id -> newest version, once "Check for updates" has run
        self._checking = False
        self._hw_started = False
        root = QVBoxLayout(self); root.setContentsMargins(26, 22, 26, 18); root.setSpacing(12)
        head = QHBoxLayout()
        col = QVBoxLayout(); col.setSpacing(2)
        t = QLabel("Local AI & add-ons"); t.setProperty("role", "h1")
        self.sub = _muted("Jarvis runs its own AI on this PC. Private, works offline, no other app needed.", 10)
        col.addWidget(t); col.addWidget(self.sub); head.addLayout(col, 1)
        self.state_pill = Pill("Checking…", "muted"); head.addWidget(self.state_pill, 0, Qt.AlignTop)
        root.addLayout(head)
        self.scroll = QScrollArea(); self.scroll.setWidgetResizable(True); self.scroll.setFrameShape(QFrame.NoFrame)
        self.host = QWidget(); self.host.setObjectName("scrollhost"); self.host.setStyleSheet("QWidget#scrollhost{background:transparent;}")
        self.body = QVBoxLayout(self.host); self.body.setContentsMargins(0, 0, 8, 16); self.body.setSpacing(12)
        self.scroll.setWidget(self.host)
        root.addWidget(self.scroll, 1)
        # downloads report from worker threads -> one queued signal
        self.taskChanged.connect(self._on_task)
        self._cb = lambda task: self.taskChanged.emit(task)
        C.manager.listeners.append(self._cb)
        self.destroyed.connect(lambda *_, cb=self._cb: C.manager.listeners.remove(cb) if cb in C.manager.listeners else None)
        self.hwReady.connect(self.rebuild)
        self.updatesChecked.connect(self._updates_done)
        self._rebuild_timer = QTimer(self); self._rebuild_timer.setSingleShot(True); self._rebuild_timer.timeout.connect(self.rebuild)
        self._status_timer = QTimer(self); self._status_timer.timeout.connect(self._tick); self._status_timer.start(2500); gate(self, self._status_timer, on_show=self._tick)
        self.rebuild()

    def showEvent(self, e):
        if not self._hw_started:
            self._hw_started = True
            threading.Thread(target=lambda: (L.hardware(), self.hwReady.emit()), daemon=True, name="hw-probe").start()
        super().showEvent(e)
        self.rebuild()

    # ------------------------------------------------------------------------------- helpers
    def _later(self):
        self._rebuild_timer.start(60)

    def _clear(self, lay):
        clear_layout(lay)

    def _say(self, level, title, text=""):
        self.toast.emit(level, title, text)

    def _on_task(self, task):
        """A download moved on. Update the bar in place; rebuild when it finished, failed or was cancelled."""
        if task.state in ("running", "queued"):
            pairs = self.bars.get(task.cid)
            if pairs:
                for bar, txt in pairs:                       # the same download can be on screen twice (setup card + its own row)
                    try:
                        bar.setValue(int(task.progress * 1000)); txt.setText(task.text[:48])
                    except RuntimeError:
                        pass
            else:
                self._later()
            return
        if task.state == "error":
            self._say("error", "Download failed", task.error[:160])
        elif task.state == "done":
            comp = C.manager.get(task.cid)
            self._say("success", "Ready", f"{comp.title if comp else task.cid} is installed.")
        self._later()

    def _tick(self):
        """Every few seconds: refresh the loaded-model line (memory in use) without rebuilding the page."""
        if hasattr(self, "mem_lbl"):
            try:
                self.mem_lbl.setText(self._loaded_text())
            except RuntimeError:
                pass

    def _loaded_text(self) -> str:
        st = L.engine.status()
        if not st["loaded"]:
            return "No model is loaded right now - they load when needed and unload after a few idle minutes, so they use no memory while you are not using them."
        bits = []
        for mid, row in st["loaded"].items():
            m = L.find_model(mid)
            bits.append(f"{m.name if m else mid}: {row['memory_mb']} MB in memory")
        return "In memory now - " + ", ".join(bits)

    # ------------------------------------------------------------------------------- build
    def rebuild(self):
        keep = self.scroll.verticalScrollBar().value()
        self.bars = {}
        self._clear(self.body)
        try:
            self._build()
        except Exception:
            from Backend.core.Config import log
            log.exception("local AI page failed to build")
        self.body.addStretch(1)
        QTimer.singleShot(0, lambda: self.scroll.verticalScrollBar().setValue(keep))

    def _build(self):
        hw = L._hw
        ready = L.engine.configured()
        v, comp = L.installed_engine()
        blocked = L.engine.blocked()
        self.state_pill.set("Blocked by Windows" if blocked else "Ready · offline" if ready else "Not set up" if not comp else "Engine installed · no model",
                            "err" if blocked else "ok" if ready else "warn")
        if L.engine.blocked():
            self.body.addWidget(self._blocked_card(L.engine.blocked()))
        elif not ready and L.engine_setup_needed():
            self.body.addWidget(self._first_run())
        self.body.addWidget(self._status_card(hw, comp, v))
        self.body.addWidget(self._features_card())
        self.body.addWidget(self._models_card(hw))
        self.body.addWidget(self._components_card())

    # ---- first run
    def _first_run(self):
        plan = Features.first_run_plan()
        busy = [C.manager.tasks[i] for i in plan["ids"] if C.manager.busy(i)]
        if busy:
            card = Card("Setting up Jarvis AI", "download", radius=20)
            card.body.addWidget(_muted("Jarvis is downloading its own AI in the background - once, about 430 MB. Commands like apps, volume and timers already work; "
                                       "conversation follows as soon as it's ready.", 10))
            for t in busy:
                comp = C.manager.get(t.cid)
                row = CompRow(comp.title if comp else t.cid, comp.description if comp else "")
                bar, txt = row.progress()
                bar.setValue(int(t.progress * 1000)); txt.setText(t.text[:44])
                self.bars.setdefault(t.cid, []).append((bar, txt))
                card.body.addWidget(row)
            return card
        card = Card("Set up Jarvis AI", "zap", radius=20)
        card.body.addWidget(_muted(f"A small AI that runs on this PC: it understands your commands in about a second, works without internet and sends nothing anywhere. "
                                   f"One download of about {_mb(plan['size_mb'])}. You can add a bigger model for better conversations afterwards.", 10))
        row = QHBoxLayout()
        go = QPushButton("Set up now"); go.setProperty("kind", "primary"); go.setCursor(Qt.PointingHandCursor)
        go.clicked.connect(lambda: (Features.run_first_run(), self._say("info", "Setting up offline AI", "Downloading in the background - you can keep using Jarvis."), self._later()))
        row.addWidget(go); row.addStretch(1)
        card.body.addLayout(row)
        return card

    # ---- Windows blocked the engine
    def _blocked_card(self, info):
        card = Card("Windows blocked the offline AI engine", "shield", radius=20)
        sac = {"on": "Smart App Control is on", "evaluation": "Smart App Control is in evaluation mode"}.get(info.get("app_control"), "Windows' app control")
        f = info.get("file") or "one of its files"
        card.body.addWidget(_muted(f"{sac} and doesn't trust {f} from llama.cpp build {info.get('build') or '?'} - its authors don't sign their programs, "
                                   "and Windows allows no exception for a single program. Nothing is wrong with your PC. Until this is solved Jarvis uses "
                                   "the cloud (if you added a key) or Ollama, and simple commands still work offline.", 10))
        if info.get("searching"):
            card.body.addWidget(_muted("Looking for a recent build Windows accepts…", 10))
        row = QHBoxLayout(); row.setSpacing(8)

        def btn(text, fn, kind="ghost", tip=""):
            b = QPushButton(text); b.setProperty("kind", kind); b.setCursor(Qt.PointingHandCursor); b.clicked.connect(fn)
            if tip:
                b.setToolTip(tip)
            row.addWidget(b)
            return b
        t = btn("Try other builds", lambda: (L.engine.find_trusted_build(info.get("variant") or "cpu"), self._say("info", "Local AI", "Trying other engine builds…"), self._later()),
                "primary", "Windows trusts some builds and not others. Jarvis downloads a few recent ones (30 MB each) and keeps the first that runs.")
        t.setEnabled(not info.get("searching"))
        btn("Use Ollama instead", self._use_ollama, tip="Ollama's programs are signed by their maker, so Windows usually lets them run. "
                                                         "Jarvis starts it and fetches a small model (about 400 MB).")
        btn("Smart App Control settings", lambda: self._open_uri("windowsdefender://appbrowser"),
            tip="Windows Security > App & browser control. Turning Smart App Control off lets the engine run (it lowers that protection).")
        btn("Try again", lambda: (L.engine.clear_block(), self._later()), tip="After changing Windows settings: forget the block and try the engine again.")
        row.addStretch(1)
        card.body.addLayout(row)
        return card

    def _open_uri(self, uri):
        try:
            os.startfile(uri)                                                 # noqa: S606 (Windows only)
        except Exception:
            self._say("info", "Smart App Control", "Open Windows Security > App & browser control > Smart App Control settings.")

    def _use_ollama(self):
        self._say("info", "Ollama", "Setting up Ollama…")

        def work():
            ok, msg = Features.use_ollama(lambda pct, text: None)
            self.toast.emit("success" if ok else "warn", "Ollama", msg)
            self.hwReady.emit()                                               # (re-uses the queued rebuild signal)
        threading.Thread(target=work, daemon=True, name="use-ollama").start()

    # ---- status + settings
    def _status_card(self, hw, comp, variant):
        card = Card("This PC", "cpu")
        card.body.addWidget(_muted(hw.summary() if hw else "Checking what this PC can run…", 10.5))
        if hw:
            rec = L.recommend(hw)
            smart = L.BY_ID.get(rec["smart"] or "")
            card.body.addWidget(_muted("Recommended here: the Quick model for commands" + (f", plus {smart.name.split(' · ')[0]} for conversations." if smart
                                       else ". It also handles conversation - this PC is best kept to the small model."), 10))
        eng = QLabel()
        if comp:
            nice = {"cpu": "processor", "vulkan": "graphics card (Vulkan)", "cuda": "NVIDIA graphics card (CUDA)"}.get(variant, variant)
            eng.setText(f"AI engine: {nice} · version {comp.version() or '?'}")
        else:
            eng.setText("AI engine: not installed yet")
        eng.setStyleSheet("background:transparent;"); card.body.addWidget(eng)
        self.mem_lbl = _muted(self._loaded_text(), 9.5)
        card.body.addWidget(self.mem_lbl)
        # controls
        grid = QHBoxLayout(); grid.setSpacing(18); grid.setAlignment(Qt.AlignTop)
        grid.addLayout(self._setting("Use Jarvis AI", self._switch("LocalAI", True), None))
        grid.addLayout(self._setting("Where AI runs", self._combo("AIMode", [("auto", "Automatic"), ("local", "Only this PC"), ("cloud", "Only the cloud")]),
                                     "Automatic: commands are understood on this PC; conversation uses the cloud when you're online and have a key, this PC otherwise."))
        grid.addLayout(self._setting("Graphics card", self._combo("LocalGPU", [("auto", "Automatic"), ("cpu", "Processor only"), ("vulkan", "Vulkan · any graphics card"), ("cuda", "CUDA · NVIDIA (faster, 450 MB)")]), "Which engine build runs the models. Automatic picks the best for this PC."))
        grid.addLayout(self._setting("Keep in memory", self._combo("LocalKeepAliveMin", [("2", "2 min"), ("10", "10 min"), ("30", "30 min"), ("0", "Always")]), "Models unload after this long without use so they do not take memory."))
        card.body.addLayout(grid)
        roles = QHBoxLayout(); roles.setSpacing(18); roles.setAlignment(Qt.AlignTop)
        roles.addLayout(self._setting("Conversation model (offline)", self._model_combo("smart"), "Which model talks with you when the cloud isn't used."))
        roles.addLayout(self._setting("Command reader", self._combo("CommandReader", [("auto", "Automatic"), ("quick", "Quick 0.5B · fastest"), ("balanced", "Balanced 1.5B · understands better")]),
                                      "The model that reads every command. Automatic uses Balanced when it is installed and this PC has 6 GB of memory or more "
                                      "(a second or two per command); every action is also checked against your own words before it runs."))
        card.body.addLayout(roles)
        row = QHBoxLayout()
        unload = QPushButton("Free memory now"); unload.setProperty("kind", "ghost"); unload.setCursor(Qt.PointingHandCursor)
        unload.setToolTip("Unload the models from memory now. They load again when needed."); unload.clicked.connect(lambda: (L.engine.unload(), W.unload(), self._tick()))
        test = QPushButton("Try it"); test.setProperty("kind", "ghost"); test.setCursor(Qt.PointingHandCursor); test.clicked.connect(self._try_it)
        test.setToolTip("Ask the built-in AI a quick question to see that it works.")
        row.addWidget(unload); row.addWidget(test); row.addStretch(1)
        card.body.addLayout(row)
        return card

    def _setting(self, label, widget, tip):
        box = QVBoxLayout(); box.setSpacing(4)
        l = _muted(label, 9); box.addWidget(l)
        if tip:
            widget.setToolTip(tip); l.setToolTip(tip)
        box.addWidget(widget, 0, Qt.AlignLeft)
        return box

    def _switch(self, key, default):
        sw = Switch(Config.flag(key, default))
        sw.toggled.connect(lambda on, k=key: (Config.save({k: "On" if on else "Off"}), self._later()))
        return sw

    def _combo(self, key, options):
        c = QComboBox()
        cur = Config.get(key, options[0][0])
        for k, label in options:
            c.addItem(label, k)
        c.setCurrentIndex(max(0, c.findData(cur)))
        c.setMinimumWidth(150)
        c.activated.connect(lambda _i, k=key, w=c: self._set_setting(k, w.currentData()))
        return c

    def _set_setting(self, key, value):
        Config.save({key: value})
        if key in ("LocalGPU",):
            L.engine.unload()                                             # the next request starts the right engine build
            ids = [f"engine:llama:{L.choose_variant()}"]
            started = C.manager.ensure(ids)
            if started:
                self._say("info", "Downloading engine", "The engine for that setting wasn't installed - downloading it now.")
            self._later()

    def _model_combo(self, role):
        c = QComboBox(); c.setMinimumWidth(240)
        c.addItem("Automatic", "")
        for m in L.installed_models():
            if role in m.roles or (role == "smart" and m.params_b >= 1):
                c.addItem(f"{m.name}  ·  {m.params}", m.id)
        if role == "smart":
            c.addItem("Quick model only", "none")
        key = "LocalFastModel" if role == "fast" else "LocalSmartModel"
        cur = Config.get(key, "")
        c.setCurrentIndex(max(0, c.findData(cur)))
        c.activated.connect(lambda _i, k=key, w=c: (Config.save({k: "" if w.currentData() == "" else w.currentData()}), self._later()))
        auto = L.selected(role)
        if auto is not None and cur == "":
            c.setItemText(0, f"Automatic  ·  {auto.name}")
        return c

    def _try_it(self):
        self._say("info", "Local AI", "Asking the built-in model…")

        def work():
            from Backend.ai import LLM
            import time
            try:
                t0 = time.time()
                m, j = L.engine.complete("background", [{"role": "user", "content": "Reply with one short friendly sentence saying you are running locally on this PC."}], max_tokens=40)
                txt = ((j.get("choices") or [{}])[0].get("message") or {}).get("content", "").strip()
                self.toast.emit("success", f"{m.name} · {time.time() - t0:.1f}s", txt[:140] or "It answered.")
            except L.LocalError as e:
                self.toast.emit("warn", "Local AI", e.user_message[:160])
            except Exception as e:
                self.toast.emit("error", "Local AI", str(e)[:140])
        threading.Thread(target=work, daemon=True).start()

    # ---- features (switches)
    def _features_card(self):
        card = Card("Features", "layers")
        card.body.addWidget(_muted("Switch a feature on and Jarvis downloads and sets up everything it needs. Switching it off keeps the files until you remove them below.", 9.5))
        for f in Features.features():
            st = Features.status(f)
            row = QHBoxLayout(); row.setSpacing(12)
            col = QVBoxLayout(); col.setSpacing(1)
            t = QLabel(f.title); t.setFont(theme.font(10.5, True)); t.setStyleSheet("background:transparent;")
            col.addWidget(t); col.addWidget(_muted(f.description, 9.5))
            row.addLayout(col, 1)
            if f.id == "whisper":
                mc = QComboBox(); mc.setFixedWidth(195)
                for m in W.MODELS:
                    mc.addItem(f"{m.name} · {m.size_mb} MB", m.name)
                mc.setCurrentIndex(max(0, mc.findData(W.model_name())))
                mc.setToolTip("Whisper model size: bigger understands better but is slower.")
                mc.activated.connect(lambda _i, w=mc: self._pick_whisper(w.currentData()))
                row.addWidget(mc)
            state = {"downloading": ("Downloading…", "accent"), "error": ("Download failed", "err"), "ready": ("Ready", "ok"),
                     "needs download": (f"Needs {_mb(st['size_mb'])}", "warn"), "off": ("", "muted")}[st["state"]]
            if state[0]:
                lab = QLabel(state[0]); lab.setStyleSheet(f"color:{theme.C[state[1]]}; background:transparent;"); lab.setFont(theme.font(9.5, True)); row.addWidget(lab)
            if st["state"] in ("needs download", "error"):
                b = QPushButton("Download"); b.setProperty("kind", "ghost"); b.setCursor(Qt.PointingHandCursor)
                b.clicked.connect(lambda _=False, fid=f.id: self._enable(fid)); row.addWidget(b)
            sw = Switch(st["enabled"])
            sw.toggled.connect(lambda on, fid=f.id: self._toggle_feature(fid, on))
            row.addWidget(sw)
            wrap = QWidget(); wrap.setLayout(row); wrap.setStyleSheet("background:transparent;")
            card.body.addWidget(wrap)
            if st["error"] and st["state"] == "error":
                card.body.addWidget(_muted("  " + st["error"][:160], 9))
        return card

    def _enable(self, fid):
        ok, msg = Features.enable(fid)
        self._say("success" if ok else "warn", "Feature", msg)
        self._later()

    def _toggle_feature(self, fid, on):
        ok, msg = Features.enable(fid) if on else Features.disable(fid)
        self._say("success" if ok else "warn", "Feature", msg)
        self._later()

    def _pick_whisper(self, name):
        Config.save({"WhisperModel": name})
        W.unload()
        f = Features.get("whisper")
        if f.enabled() and not f.ready():
            Features.provision(f)
        self._later()

    # ---- models
    def _models_card(self, hw):
        card = Card("AI models", "database")
        card.body.addWidget(_muted("Three choices, all quick. The Quick model reads every command and is installed by itself; Balanced or Smart make offline "
                                   "conversations better if this PC has the memory. Everything runs in Jarvis' own engine on this PC.", 9.5))
        rec = L.recommend(hw) if hw else {}
        fast_sel, smart_sel = L.selected("fast"), L.selected("smart")
        models = sorted(L.CATALOG, key=lambda m: m.params_b) + [m for m in (L.custom_model_info(c["id"]) for c in L.custom_models()) if m]
        for m in models:
            cid = f"model:{m.id}"
            comp = C.manager.get(cid)
            if comp is None:
                continue
            badges = [(m.params, "accent")] if m.params_b else []
            if m.id in (rec.get("fast"), rec.get("smart")):
                badges.append(("recommended", "warn"))
            if fast_sel and m.id == fast_sel.id:
                badges.append(("reads commands", "ok"))
            if smart_sel and m.id == smart_sel.id and not (fast_sel and smart_sel.id == fast_sel.id):
                badges.append(("talks with you", "ok"))
            why = L.fits(m, hw) if hw else ""
            meta = f"{m.blurb}  ·  {_mb(m.size_mb) if m.size_mb else 'your file'}" + (f"  ·  ⚠ {why}" if why else "")
            row = CompRow(m.name, meta, badges)
            self._comp_actions(row, comp, m)
            card.body.addWidget(row)
        add = QPushButton("Add your own model…"); add.setProperty("kind", "ghost"); add.setCursor(Qt.PointingHandCursor)
        menu = QMenu(add)
        menu.addAction("From a .gguf file on this PC…", self._add_file)
        menu.addAction("From a download link…", self._add_url)
        add.setMenu(menu)
        add.setToolTip("Use any GGUF model: a file you already have, or a direct download link (for example from Hugging Face).")
        card.body.addWidget(add, 0, Qt.AlignLeft)
        return card

    def _comp_actions(self, row, comp, model=None):
        """The buttons of one component row, depending on its state."""
        task = C.manager.tasks.get(comp.id)
        if C.manager.busy(comp.id):
            bar, txt = row.progress()
            bar.setValue(int((task.progress if task else 0) * 1000)); txt.setText((task.text if task else "Starting…")[:44])
            self.bars.setdefault(comp.id, []).append((bar, txt))
            row.icon_button("x", "Cancel this download", lambda cid=comp.id: (C.manager.cancel(cid), self._later()), True)
            return
        if comp.installed():
            if model is not None:
                if "fast" in model.roles and L.selected("fast") is not None and L.selected("fast").id != model.id and (model.tools or model.params_b < 2):
                    row.button("Use as fast", lambda mid=model.id: (Config.save({"LocalFastModel": mid}), self._later()), tip="Use this model for commands and background tasks.")
                if "smart" in model.roles or model.params_b >= 1:
                    sel = L.selected("smart")
                    if sel is None or sel.id != model.id:
                        row.button("Use as smart", lambda mid=model.id: (Config.save({"LocalSmartModel": mid}), self._later()), tip="Use this model for conversation and reasoning.")
            if comp.id in self.updates and self.updates[comp.id] and self.updates[comp.id] != comp.version():
                row.button(f"Update to {self.updates[comp.id]}", lambda cid=comp.id: self._install(cid), "primary")
            sz = comp.size()
            row.label("Installed" + (f" · {C.human(sz)}" if sz else ""), "ok")
            row.icon_button("trash-2", "Remove\nDeletes the downloaded files. You can download again any time.", lambda c=comp: self._remove(c), True)
            return
        if task and task.state == "error":
            row.label("Failed", "err")
        row.button(f"Download · {_mb(comp.size_mb)}" if comp.size_mb else "Download", lambda cid=comp.id: self._install(cid), "primary")

    def _install(self, cid):
        try:
            C.manager.install(cid)
        except C.ComponentError as e:
            self._say("warn", "Download", str(e))
        self._later()

    def _remove(self, comp):
        size = comp.size()
        ask = f"Remove “{comp.title}”?" + (f" This frees {C.human(size)}." if size else "") + " You can download it again whenever you like."
        if getattr(comp, "meta", {}).get("custom") and isinstance(comp, L.LocalFileComponent):
            ask = f"Forget “{comp.title}”? Your file stays where it is - Jarvis just stops listing it."
        if QMessageBox.question(self, "Remove", ask, QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        try:
            if comp.id.startswith("model:"):
                L.engine.unload(comp.id[6:])
            elif comp.id == W.ENGINE_ID or comp.id.startswith("stt:"):
                W.unload()
            elif comp.id.startswith("engine:llama"):
                L.engine.unload()
            C.manager.remove(comp.id)
            self._say("success", "Removed", f"{comp.title} was removed.")
        except C.ComponentError as e:
            self._say("warn", "Couldn't remove", str(e))
        except OSError as e:
            self._say("warn", "Couldn't remove", f"A file is still in use ({e.__class__.__name__}). Close the program using it and try again.")
        self._later()                      # never rebuild inside the click of a row that the rebuild removes

    def _add_file(self):
        path = dialogs.open_file(self, "Choose a model file", "", "GGUF models (*.gguf)")
        if path:
            self._add_custom(path)

    def _add_url(self):
        d = EditDialog("Add a model from a link", [("src", "Direct link to a .gguf file", "line", "", "https://huggingface.co/…/model-Q4_K_M.gguf")], self)
        d.validator = lambda dlg: "" if dlg.value("src").lower().startswith(("http://", "https://")) and ".gguf" in dlg.value("src").lower() else "Paste a link that ends in .gguf"
        if d.exec_() == QDialog.Accepted:
            self._add_custom(d.value("src"))

    def _add_custom(self, src):
        import re
        d = EditDialog("About this model", [("name", "Name", "line", re.sub(r"[-_.]+", " ", os.path.splitext(os.path.basename(src.split("?")[0]))[0]).title(), ""),
                                           ("params", "Size in billions of parameters (1B = 1)", "line", "1", "0.5, 1, 3, 7"),
                                           ("tools", "Understands tool calls?", "choice", ("no", [("no", "No / not sure"), ("yes", "Yes")]), "")], self)

        def check(dlg):
            try:
                return "" if 0.05 <= float(dlg.value("params").replace(",", ".")) <= 100 else "Enter a number like 0.5, 1 or 7."
            except ValueError:
                return "Enter a number like 0.5, 1 or 7."
        d.validator = check
        if d.exec_() != QDialog.Accepted:
            return
        try:
            cid = L.add_custom_model(src, d.value("name"), float(d.value("params").replace(",", ".")), d.value("tools") == "yes")
        except C.ComponentError as e:
            self._say("warn", "Add model", str(e)); return
        if src.lower().startswith("http"):
            C.manager.install(cid)
        self._later()

    # ---- components
    def _components_card(self):
        card = Card("Downloads & storage", "hard-drive")
        used = C.manager.disk_used()
        top = QHBoxLayout()
        top.addWidget(_muted(f"Jarvis' downloads use {C.human(used)} in total. Each piece can be updated or removed on its own.", 10), 1)
        chk = QPushButton("Checking…" if self._checking else "Check for updates"); chk.setProperty("kind", "ghost"); chk.setCursor(Qt.PointingHandCursor); chk.setEnabled(not self._checking)
        chk.clicked.connect(self._check_updates)
        opn = QPushButton("Open folder"); opn.setProperty("kind", "ghost"); opn.setCursor(Qt.PointingHandCursor); opn.clicked.connect(self._open_folder)
        top.addWidget(chk); top.addWidget(opn)
        card.body.addLayout(top)
        groups = {}
        for c in C.manager.all():
            if c.id.startswith("model:"):
                continue
            groups.setdefault(c.group, []).append(c)
        for g in ("Local AI engine", "Voice", "Add-ons"):
            comps = groups.get(g, [])
            if not comps:
                continue
            card.body.addWidget(_section(g))
            for c in comps:
                if g == "Local AI engine" and not c.installed() and c.meta.get("variant") not in ("cpu", L.choose_variant()) and not C.manager.busy(c.id):
                    continue                                    # only the build that fits this PC is offered (others appear once installed)
                row = CompRow(c.title, c.description or "", [(c.version(), "muted")] if c.installed() and c.version() else [])
                self._comp_actions(row, c)
                card.body.addWidget(row)
        return card

    def _open_folder(self):
        p = C.root()
        p.mkdir(parents=True, exist_ok=True)
        try:
            if sys.platform == "win32":
                os.startfile(str(p))
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(p)])
            else:
                subprocess.Popen(["xdg-open", str(p)])
        except Exception:
            self._say("warn", "Open folder", str(p))

    def _check_updates(self):
        self._checking = True
        self._later()

        def work():
            found = {}
            for c in C.manager.all():
                try:
                    if c.installed() and isinstance(c, C.ArchiveComponent):
                        found[c.id] = c.latest_version()
                except Exception:
                    pass
            self.updatesChecked.emit(found)
        threading.Thread(target=work, daemon=True, name="update-check").start()

    def _updates_done(self, found):
        self._checking = False
        self.updates.update(found)
        newer = [cid for cid, v in found.items() if v and C.manager.get(cid) and C.manager.get(cid).version() != v]
        self._say("success" if newer else "info", "Updates", f"{len(newer)} update{'s' if len(newer) != 1 else ''} available." if newer else "Everything is up to date.")
        self.rebuild()
