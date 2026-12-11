# -*- coding: utf-8 -*-
"""Customize page: pick the Home orb (with live previews you can put into any state), the app icon, and the Dynamic Island look.

Choices apply instantly and are saved to .env straight away - no Save button needed.
"""
import math
import os
import subprocess
import sys
import threading

from PyQt5.QtCore import QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QPainter, QPen
from PyQt5.QtWidgets import (QFileDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget)

from Backend.core import Config
from Frontend.GUI.idle import gate
from Frontend.GUI import appicon, icons, theme
from Frontend.GUI.flow import FlowLayout
from Frontend.GUI.pages.designer import IslandDesigner, OrbOptionsCard
from Frontend.GUI.visuals.glass import GlassOrb
from Frontend.GUI.visuals.phosphor import PhosphorOrb
from Frontend.GUI.pages.settings import Segmented
from Frontend.GUI.widgets import AuraOrb, Card, ParticleOrb, ReactorOrb, Spinner

ORBS = [
    ("Glass", "Glass", "A crystal orb with a flowing band of light. It follows your voice and stretches into a ribbon.", GlassOrb),
    ("Reactor", "Reactor", "Arc-reactor rings and ticks that spin and pulse.", ReactorOrb),
    ("Particles", "Particles", "A 3D sphere of glowing dots that breathes.", ParticleOrb),
    ("Aura", "Aura", "A soft, calm gradient glow.", AuraOrb),
    ("Phosphor", "Phosphor", "A glowing ring of phosphor light that swirls with your voice (GPU).", PhosphorOrb),
]
STATES = ["Idle", "Listening", "Thinking", "Speaking"]


class OrbTile(QFrame):
    picked = pyqtSignal(str)

    def __init__(self, key, title, desc, cls, selected):
        super().__init__()
        self.key, self.selected = key, selected
        self.setFixedWidth(250)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(f"{title}\n{desc}\nClick to use it on the Home page.")
        lay = QVBoxLayout(self); lay.setContentsMargins(14, 14, 14, 16); lay.setSpacing(6)
        self.orb = cls()
        self.orb.setMinimumSize(0, 0); self.orb.setFixedSize(220, 200)
        self.orb.setAttribute(Qt.WA_TransparentForMouseEvents, True)      # the whole tile is the button
        lay.addWidget(self.orb, 0, Qt.AlignHCenter)
        self.t = QLabel(title); self.t.setFont(theme.font(11.5, True)); self.t.setAlignment(Qt.AlignCenter)
        self.d = QLabel(desc); self.d.setWordWrap(True); self.d.setAlignment(Qt.AlignCenter)
        self.d.setProperty("role", "muted"); self.d.setFont(theme.font(9))
        lay.addWidget(self.t); lay.addWidget(self.d)
        self.restyle()

    def set_selected(self, on):
        self.selected = on
        self.restyle()

    def restyle(self):
        C = theme.C
        border = C["accent"] if self.selected else C["border"]
        self.setObjectName("orbtile")
        self.setStyleSheet(f"QFrame#orbtile{{background:{C['panel']}; border:{2 if self.selected else 1}px solid {border}; border-radius:18px;}}"
                           f"QFrame#orbtile:hover{{border-color:{C['accent']};}} QLabel{{background:transparent; border:none;}}")
        self.t.setStyleSheet(f"color:{C['accent'] if self.selected else C['text']}; background:transparent;")
        self.update()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self.rect().contains(e.pos()):
            self.picked.emit(self.key)
        super().mouseReleaseEvent(e)

    def paintEvent(self, e):
        super().paintEvent(e)
        if self.selected:                                  # a check badge in the corner
            p = QPainter(self); p.setRenderHint(QPainter.Antialiasing)
            p.setPen(Qt.NoPen); p.setBrush(QColor(theme.C["accent"]))
            p.drawEllipse(self.width() - 34, 10, 22, 22)
            x, y = self.width() - 34, 10
            p.setPen(QPen(QColor("#FFFFFF"), 2.4, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)); p.setBrush(Qt.NoBrush)
            p.drawPolyline(QPointF(x + 6, y + 11.5), QPointF(x + 10, y + 15.5), QPointF(x + 16.5, y + 7.5))


ICON_INFO = {
    "Orb": ("Follow my orb", "Uses whichever orb you picked for the Home page."),
    "Glass": ("Glass", "A crystal orb with a ribbon of light."),
    "Reactor": ("Reactor", "Arc-reactor rings and ticks."),
    "Particles": ("Particles", "A sphere of glowing dots."),
    "Phosphor": ("Phosphor", "A swirling ring of light."),
    "Aura": ("Aura", "A soft, calm glow."),
    "Classic": ("Classic", "The original Jarvis icon."),
    "Custom": ("My own image", "Use any picture. It is cropped to a square."),
}


class IconTile(QFrame):
    picked = pyqtSignal(str)

    def __init__(self, key, selected):
        super().__init__()
        self.key, self.selected = key, selected
        title, desc = ICON_INFO[key]
        self.setFixedSize(132, 150)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(f"{title}\n{desc}\nClick to use it as the Jarvis app icon (window, taskbar and tray).")
        lay = QVBoxLayout(self); lay.setContentsMargins(10, 12, 10, 10); lay.setSpacing(6)
        self.pic = QLabel(); self.pic.setFixedSize(84, 84); self.pic.setAlignment(Qt.AlignCenter); self.pic.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.t = QLabel(title); self.t.setFont(theme.font(10, True)); self.t.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.pic, 0, Qt.AlignHCenter); lay.addWidget(self.t)
        self.reload()

    def reload(self):
        has_custom = appicon.custom_path().is_file()
        if self.key == "Custom" and not has_custom:               # nothing chosen yet: an invitation, not a fake preview
            self.pic.setPixmap(icons.pixmap("image", theme.C["muted"], 38))
        else:
            self.pic.setPixmap(appicon.pixmap(84, self.key))
        self.restyle()

    def set_selected(self, on):
        self.selected = on
        self.restyle()

    def restyle(self):
        C = theme.C
        self.setObjectName("icontile")
        self.setStyleSheet(f"QFrame#icontile{{background:{C['panel']}; border:{2 if self.selected else 1}px solid {C['accent'] if self.selected else C['border']}; border-radius:16px;}}"
                           f"QFrame#icontile:hover{{border-color:{C['accent']};}} QLabel{{background:transparent; border:none;}}")
        self.t.setStyleSheet(f"color:{C['accent'] if self.selected else C['text']}; background:transparent;")

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self.rect().contains(e.pos()):
            self.picked.emit(self.key)
        super().mouseReleaseEvent(e)


class IslandPreview(QWidget):
    """A small mock of the island's "Listening" pill, drawn with the same palette the real island will use."""

    def __init__(self):
        super().__init__()
        self.setFixedHeight(84)
        self._lay = QHBoxLayout(self); self._lay.setContentsMargins(26, 14, 26, 14); self._lay.setSpacing(12)
        self.refresh()
        self._lv = 0.0
        self._t = QTimer(self); self._t.timeout.connect(self._demo); self._t.start(40); gate(self, self._t)
        self._n = 0

    def refresh(self):
        while self._lay.count():
            item = self._lay.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        pal = theme.island_pal()
        orb = GlassOrb(pal=pal, interactive=False); orb.setMinimumSize(0, 0); orb.setFixedSize(46, 46); orb.set_state("listening")
        txt = QLabel("Listening…"); txt.setFont(theme.font(11.5, True)); txt.setStyleSheet(f"color:{pal['text']}; background:transparent;")
        rib = GlassOrb(ribbon=True, pal=pal, interactive=False); rib.setFixedSize(120, 34); rib.set_state("listening")
        self._lay.addStretch(1); self._lay.addWidget(orb); self._lay.addWidget(txt); self._lay.addSpacing(30); self._lay.addWidget(rib); self._lay.addStretch(1)
        self._orbs = [orb, rib]

    def _demo(self):
        self._n += 1
        v = 0.55 + 0.4 * math.sin(self._n * 0.23) * math.sin(self._n * 0.071 + 1)
        for o in self._orbs:
            o.set_level(max(0.0, v))

    def paintEvent(self, _):
        pal = theme.island_pal()
        p = QPainter(self); p.setRenderHint(QPainter.Antialiasing)
        w = min(self.width() - 4, 400)
        r = QRectF((self.width() - w) / 2, 2, w, self.height() - 4)
        p.setPen(QPen(QColor(theme.C["border"]), 1)); p.setBrush(QColor(pal["bg"]))
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)


class CustomizePage(QWidget):
    orbChosen = pyqtSignal(str)
    islandLookChanged = pyqtSignal()
    iconChanged = pyqtSignal()                  # the app icon changed: window, taskbar, tray and title bar must update
    _shortcutDone = pyqtSignal(bool, str)
    goSettings = pyqtSignal(str)

    def __init__(self, engine=None):
        super().__init__()
        self.engine = engine
        outer = QVBoxLayout(self); outer.setContentsMargins(0, 0, 0, 0)
        sc = QScrollArea(); sc.setWidgetResizable(True); sc.setFrameShape(QFrame.NoFrame)
        sc.setStyleSheet("QScrollArea{background:transparent;} QScrollArea>QWidget>QWidget{background:transparent;}")
        outer.addWidget(sc)
        body = QWidget(); sc.setWidget(body)
        col = QVBoxLayout(body); col.setContentsMargins(28, 22, 28, 28); col.setSpacing(16)

        head = QLabel("Customize"); head.setFont(theme.font(20, True)); head.setStyleSheet("background:transparent;")
        sub = QLabel("Make Jarvis look the way you like. Changes apply instantly."); sub.setProperty("role", "muted")
        col.addWidget(head); col.addWidget(sub)

        # ------------------------------------------------ Home orb
        card = Card("Home orb", "sliders")
        row = QHBoxLayout(); row.setSpacing(10)
        lab = QLabel("Preview as"); lab.setProperty("role", "muted"); lab.setFont(theme.font(9.5))
        self.state_seg = Segmented(STATES, "Listening"); self.state_seg.changed.connect(self._state)
        row.addWidget(lab); row.addWidget(self.state_seg); row.addStretch(1)
        card.body.addLayout(row)
        host = QWidget(); fl = FlowLayout(host, 0, 14); host.setLayout(fl)
        cur = (Config.get("OrbStyle", "Glass") or "Glass").lower()
        self.tiles = []
        for key, title, desc, cls in ORBS:
            t = OrbTile(key, title, desc, cls, key.lower() == cur)
            t.picked.connect(self._pick)
            fl.addWidget(t); self.tiles.append(t)
        card.body.addWidget(host)
        col.addWidget(card)

        # ------------------------------------------------ options of the selected orb (Glass bubble / ribbon, Particles background ...)
        self.orb_opts = OrbOptionsCard()
        self.orb_opts.set_style((Config.get("OrbStyle", "Glass") or "Glass").capitalize())
        col.addWidget(self.orb_opts)

        # ------------------------------------------------ App icon
        ac = Card("App icon", "image")
        top = QHBoxLayout(); top.setSpacing(16)
        self.big = QLabel(); self.big.setFixedSize(104, 104); self.big.setStyleSheet("background:transparent;")
        top.addWidget(self.big)
        side = QVBoxLayout(); side.setSpacing(4)
        sl = QLabel("The icon on the window, taskbar, system tray and desktop shortcut. It follows your orb and accent colour, "
                    "or use your own picture."); sl.setWordWrap(True); sl.setProperty("role", "muted")
        pr = QHBoxLayout(); pr.setSpacing(12)
        self.p32, self.p16 = QLabel(), QLabel()
        for lab, cap in ((self.p32, "Taskbar"), (self.p16, "Tray")):
            lab.setStyleSheet("background:transparent;")
            cc = QVBoxLayout(); cc.setSpacing(2); cc.addWidget(lab, 0, Qt.AlignHCenter)
            cl = QLabel(cap); cl.setProperty("role", "muted"); cl.setFont(theme.font(8.5)); cl.setAlignment(Qt.AlignCenter); cc.addWidget(cl)
            pr.addLayout(cc)
        pr.addStretch(1)
        side.addWidget(sl); side.addLayout(pr)
        top.addLayout(side, 1)
        ac.body.addLayout(top)
        ihost = QWidget(); ifl = FlowLayout(ihost, 0, 12); ihost.setLayout(ifl)
        cur_icon = Config.get("AppIcon", "Orb") if Config.get("AppIcon", "Orb") in appicon.STYLES else "Orb"
        self.icon_tiles = []
        for key in appicon.STYLES:
            t = IconTile(key, key == cur_icon); t.picked.connect(self._icon_pick)
            ifl.addWidget(t); self.icon_tiles.append(t)
        ac.body.addWidget(ihost)
        opts = QHBoxLayout(); opts.setSpacing(14)
        lab1 = QLabel("Shape"); lab1.setProperty("role", "muted")
        self.shape_seg = Segmented(appicon.SHAPES, Config.get("AppIconShape", "Square") if Config.get("AppIconShape", "Square") in appicon.SHAPES else "Square")
        self.shape_seg.changed.connect(self._icon_shape)
        lab2 = QLabel("Colour"); lab2.setProperty("role", "muted")
        self.colour_seg = Segmented(["Follow accent", "Fixed blue"], "Follow accent" if Config.flag("AppIconFollowAccent", True) else "Fixed blue")
        self.colour_seg.changed.connect(self._icon_colour)
        for w in (lab1, self.shape_seg, lab2, self.colour_seg):
            opts.addWidget(w)
        opts.addStretch(1)
        ac.body.addLayout(opts)
        btns = QHBoxLayout(); btns.setSpacing(8)
        self.icon_msg = QLabel(""); self.icon_msg.setProperty("role", "muted"); self.icon_msg.setFont(theme.font(9)); self.icon_msg.setWordWrap(True)
        self.sc_spin = Spinner(16)
        for text, tip, fn in (("Choose my own image…", "Choose my own image\nPick a PNG or JPG. It is cropped to a square and copied into Data/Icons.", self._choose_image),
                              ("Create desktop shortcut", "Create desktop shortcut\nAdds a Jarvis shortcut to your Desktop that uses this icon.", self._shortcut),
                              ("Open icon folder", "Open icon folder\nYour custom pictures and the exported .ico file live here.", self._open_icon_folder)):
            b = QPushButton(text); b.setProperty("kind", "ghost"); b.setCursor(Qt.PointingHandCursor); b.setToolTip(tip); b.clicked.connect(fn)
            btns.addWidget(b)
            if fn == self._shortcut:
                self.sc_btn = b; btns.addWidget(self.sc_spin)
        btns.addStretch(1)
        ac.body.addLayout(btns); ac.body.addWidget(self.icon_msg)
        self._shortcutDone.connect(self._shortcut_done)
        col.addWidget(ac)
        self._icon_previews()

        # ------------------------------------------------ Island (shape, idle display, listening look, sizes, collapse time ...)
        self.island_card = IslandDesigner()
        self.island_card.changed.connect(self.islandLookChanged.emit)
        col.addWidget(self.island_card)
        lk = Card("Island colours", "sun")
        r2 = QHBoxLayout()
        txt = QVBoxLayout(); txt.setSpacing(2)
        t1 = QLabel("Island background"); t1.setFont(theme.font(10.5, True))
        t2 = QLabel("Black is always black, like an iPhone. Theme follows your Light / Dark choice."); t2.setProperty("role", "muted"); t2.setWordWrap(True)
        txt.addWidget(t1); txt.addWidget(t2)
        self.look = Segmented(["Black", "Theme"], Config.get("IslandTheme", "Black") if Config.get("IslandTheme", "Black") in ("Black", "Theme") else "Black")
        self.look.changed.connect(self._look)
        r2.addLayout(txt, 1); r2.addWidget(self.look, 0, Qt.AlignRight | Qt.AlignVCenter)
        lk.body.addLayout(r2)
        col.addWidget(lk)

        # ------------------------------------------------ more
        mc = Card("Theme, accent colour and text size", "sun")
        m = QHBoxLayout()
        ml = QLabel("Light / Dark, accent colour and font size live in Settings → Appearance."); ml.setProperty("role", "muted"); ml.setWordWrap(True)
        go = QPushButton("Open Appearance settings"); go.setCursor(Qt.PointingHandCursor); go.clicked.connect(lambda: self.goSettings.emit("look"))
        m.addWidget(ml, 1); m.addWidget(go)
        mc.body.addLayout(m)
        col.addWidget(mc)
        col.addStretch(1)

        self._n = 0
        self._tm = QTimer(self); self._tm.timeout.connect(self._drive); self._tm.start(40); gate(self, self._tm)
        self._state("Listening")

    # ------------------------------------------------------------------------------------ actions
    def _state(self, name):
        s = name.lower()
        for t in self.tiles:
            t.orb.set_state(s)

    def _drive(self):
        """Give the previews a believable voice level while 'Listening'."""
        if not self.isVisible():
            return
        self._n += 1
        v = max(0.0, 0.55 + 0.4 * math.sin(self._n * 0.23) * math.sin(self._n * 0.071 + 1))
        for t in self.tiles:
            t.orb.set_level(v)

    def _pick(self, key):
        for t in self.tiles:
            t.set_selected(t.key == key)
        Config.save({"OrbStyle": key})
        self.orb_opts.set_style(key)
        self.island_card._show(self.island_card.kinds.value())
        self.orbChosen.emit(key)
        if Config.get("AppIcon", "Orb") == "Orb":
            self._icon_changed()

    # ------------------------------------------------------------------------------------ app icon
    def _icon_previews(self):
        self.big.setPixmap(appicon.pixmap(104)); self.p32.setPixmap(appicon.pixmap(32)); self.p16.setPixmap(appicon.pixmap(16))

    def _icon_changed(self):
        cur = Config.get("AppIcon", "Orb")
        for t in self.icon_tiles:
            t.reload(); t.set_selected(t.key == cur)
        self._icon_previews()
        self.iconChanged.emit()

    def _icon_pick(self, key):
        if key == "Custom" and not appicon.custom_path().is_file():
            self._choose_image()                                       # nothing chosen yet: ask for a picture first
            return
        Config.save({"AppIcon": key})
        self.icon_msg.setText("")
        self._icon_changed()

    def _icon_shape(self, v):
        Config.save({"AppIconShape": v}); self._icon_changed()

    def _icon_colour(self, v):
        Config.save({"AppIconFollowAccent": "On" if v == "Follow accent" else "Off"}); self._icon_changed()

    def _choose_image(self):
        try:      # Qt's own dialog (the native Windows one can trip over another library's COM apartment)
            from Frontend.GUI import dialogs
            path = dialogs.open_file(self, "Choose a picture for the Jarvis icon", os.path.expanduser("~"), "Pictures (*.png *.jpg *.jpeg *.bmp *.webp);;All files (*)")
        except Exception:
            return
        if not path:
            return
        if appicon.import_custom(path):
            self.icon_msg.setText("Your picture is now the Jarvis icon.")
            self._icon_changed()
        else:
            self.icon_msg.setText("I couldn't read that picture. Try a PNG or JPG.")

    def _shortcut(self):
        self.sc_btn.setEnabled(False); self.sc_spin.start(); self.icon_msg.setText("Creating the shortcut…")
        threading.Thread(target=lambda: self._shortcutDone.emit(*appicon.create_shortcut()), daemon=True).start()

    def _shortcut_done(self, ok, msg):
        self.sc_spin.stop(); self.sc_btn.setEnabled(True); self.icon_msg.setText(msg)

    def _open_icon_folder(self):
        appicon.APPICON_DIR.mkdir(parents=True, exist_ok=True)
        try:
            os.startfile(str(appicon.APPICON_DIR)) if sys.platform == "win32" else subprocess.Popen(["xdg-open", str(appicon.APPICON_DIR)])
        except Exception as e:
            self.icon_msg.setText(f"Couldn't open the folder: {e}")

    def _look(self, v):
        Config.save({"IslandTheme": v})
        self.island_card.stage.update()
        self.islandLookChanged.emit()
