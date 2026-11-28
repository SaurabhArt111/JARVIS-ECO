# -*- coding: utf-8 -*-
"""Design tokens: calm, soft, rounded - with Light / Dark / System modes and selectable accent colours.

Signature look: layered soft surfaces, a colour-wash background, the breathing "Aura" orb, pill chips and a
floating sidebar. (Inspired by modern OS design language, not a copy of it.)
"""
import sys

from PyQt5.QtGui import QColor, QFont

ACCENTS = {   # name: (dark-mode accent, light-mode accent, secondary)
    "Blue":     ("#4C9BFF", "#0A6CFF", "#8B7BFF"),
    "Indigo":   ("#8E8CFF", "#5856D6", "#FF6AD5"),
    "Teal":     ("#3CCFD0", "#0E9AA7", "#4C9BFF"),
    "Green":    ("#4ADE80", "#1F9D55", "#3CCFD0"),
    "Orange":   ("#FFA73C", "#E4780A", "#FF5C7A"),
    "Pink":     ("#FF6B9A", "#E0306A", "#B07CFF"),
    "Graphite": ("#A8B0BF", "#4B5563", "#8B7BFF"),
}
MODES = ["System", "Light", "Dark"]

_DARK = dict(bg="#0F1014", bg2="#15161B", panel="#1A1C22", panel2="#22242C", border="#2B2E38", hover="#262932",
             text="#F3F4F7", muted="#9CA3B0", ok="#34D17A", warn="#FFB340", err="#FF6259", shadow="#000000", onaccent="#FFFFFF")
_LIGHT = dict(bg="#F3F4F8", bg2="#ECEEF3", panel="#FFFFFF", panel2="#F5F6FA", border="#E2E5EC", hover="#EEF0F5",
              text="#1A1C21", muted="#6A7280", ok="#1E9E57", warn="#D9780A", err="#D93B30", shadow="#2B3550", onaccent="#FFFFFF")
SIZES = {"Small": 10, "Medium": 11, "Large": 13}
_FAMILIES = ["Segoe UI Variable Text", "Segoe UI", "SF Pro Text", "Inter", "Helvetica Neue", "Arial"]
_MONO = ["Cascadia Mono", "Consolas", "SF Mono", "Menlo", "Courier New"]

C = {}
base_pt = 11
dark = True
_mode, _accent = "System", "Blue"


def system_is_dark() -> bool:
    if sys.platform == "win32":
        try:
            import winreg
            k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize")
            return winreg.QueryValueEx(k, "AppsUseLightTheme")[0] == 0
        except Exception:
            return True
    return True


def make_palette(is_dark: bool, accent: str) -> dict:
    d, l, a2 = ACCENTS.get(accent, ACCENTS["Blue"])
    p = dict(_DARK if is_dark else _LIGHT)
    p["accent"] = d if is_dark else l
    p["accent2"] = a2
    p["glow"] = p["accent"]
    ac = QColor(p["accent"])
    base = QColor(p["panel"])
    mix = lambda t: QColor(int(base.red() + (ac.red() - base.red()) * t), int(base.green() + (ac.green() - base.green()) * t),
                           int(base.blue() + (ac.blue() - base.blue()) * t)).name()
    p["user"] = mix(0.22 if is_dark else 0.12)       # user chat bubble
    return p


def apply(mode="System", accent="Blue", font_size="Medium"):
    global dark, base_pt, _mode, _accent
    _mode, _accent = mode if mode in MODES else "System", accent if accent in ACCENTS else "Blue"
    dark = system_is_dark() if _mode == "System" else _mode == "Dark"
    C.clear()
    C.update(make_palette(dark, _accent))
    base_pt = SIZES.get(font_size, 11)


def island_pal() -> dict:
    """Palette of the Dynamic Island. Default: always black, like on iPhone. "Theme" look: follows Light / Dark."""
    try:
        from Backend.core import Config
        follow = Config.get("IslandTheme", "Black").strip().lower() in ("theme", "match", "match app", "auto")
    except Exception:
        follow = False
    if follow and not dark:
        p = make_palette(False, _accent)
        p.update(panel="#FFFFFF", panel2="#EEF1F7", bg="#FBFCFE", text="#14161B", muted="#5F6778", border="#D9DDE6")
        return p
    p = make_palette(True, _accent)
    p.update(panel="#111111", panel2="#1B1B1D", bg="#000000", text="#F5F5F7", muted="#9A9AA2", border="#2A2A2E")
    return p


def col(key, alpha=None, pal=None) -> QColor:
    q = QColor((pal or C)[key])
    if alpha is not None:
        q.setAlpha(alpha)
    return q


def font(pt=None, bold=False, mono=False, spacing=0, weight=None) -> QFont:
    f = QFont()
    f.setFamilies(_MONO if mono else _FAMILIES)
    f.setPointSizeF(pt or base_pt)
    if weight is not None:
        f.setWeight(weight)
    elif bold:
        f.setWeight(QFont.DemiBold)
    if spacing:
        f.setLetterSpacing(QFont.AbsoluteSpacing, spacing)
    return f


def mix(a: QColor, b: QColor, t: float) -> QColor:
    return QColor(int(a.red() + (b.red() - a.red()) * t), int(a.green() + (b.green() - a.green()) * t),
                  int(a.blue() + (b.blue() - a.blue()) * t), int(a.alpha() + (b.alpha() - a.alpha()) * t))


def stylesheet() -> str:
    c = C
    fam = ", ".join(f'"{f}"' for f in _FAMILIES)
    return f"""
* {{ font-family: {fam}; color: {c['text']}; outline: none; }}
QMainWindow, QDialog {{ background: {c['bg']}; }}
QToolTip {{ background: transparent; border: none; }}
QScrollArea, QScrollArea > QWidget > QWidget {{ background: transparent; border: none; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {c['border']}; border-radius: 4px; min-height: 36px; }}
QScrollBar::handle:vertical:hover {{ background: {c['muted']}; }}
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{ background: none; height: 0; width: 0; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: {c['border']}; border-radius: 4px; min-width: 36px; }}
QLineEdit, QComboBox, QTextEdit, QSpinBox {{ background: {c['panel2']}; border: 1px solid {c['border']}; border-radius: 10px;
    padding: 8px 12px; selection-background-color: {c['accent']}; selection-color: white; }}
QLineEdit:focus, QComboBox:focus, QTextEdit:focus {{ border: 1px solid {c['accent']}; }}
QLineEdit:disabled, QComboBox:disabled {{ color: {c['muted']}; }}
QComboBox::drop-down {{ border: none; width: 26px; }}
QComboBox QAbstractItemView {{ background: {c['panel']}; border: 1px solid {c['border']}; border-radius: 10px;
    selection-background-color: {c['hover']}; selection-color: {c['accent']}; outline: none; padding: 4px; }}
QPushButton {{ border-radius: 10px; padding: 8px 16px; }}
QPushButton[kind="primary"] {{ background: {c['accent']}; color: white; border: none; font-weight: 600; }}
QPushButton[kind="primary"]:hover {{ background: {c['accent2']}; }}
QPushButton[kind="primary"]:disabled {{ background: {c['border']}; color: {c['muted']}; }}
QPushButton[kind="ghost"] {{ background: {c['panel2']}; border: 1px solid {c['border']}; color: {c['text']}; }}
QPushButton[kind="ghost"]:hover {{ border-color: {c['accent']}; color: {c['accent']}; }}
QPushButton[kind="chip"] {{ background: {c['panel']}; border: 1px solid {c['border']}; border-radius: 16px; padding: 7px 15px; color: {c['muted']}; }}
QPushButton[kind="chip"]:hover {{ border-color: {c['accent']}; color: {c['accent']}; background: {c['hover']}; }}
QLabel[role="muted"] {{ color: {c['muted']}; }}
QLabel[role="h1"] {{ font-size: 22px; font-weight: 600; }}
QLabel[role="section"] {{ color: {c['muted']}; font-size: 11px; font-weight: 600; }}
QMenu {{ background: {c['panel']}; border: 1px solid {c['border']}; border-radius: 12px; padding: 6px; }}
QMenu::item {{ padding: 8px 20px 8px 14px; border-radius: 8px; }}
QMenu::item:selected {{ background: {c['hover']}; color: {c['accent']}; }}
QMenu::separator {{ height: 1px; background: {c['border']}; margin: 5px 8px; }}
QProgressBar {{ background: {c['border']}; border: none; border-radius: 4px; height: 8px; text-align: center; color: transparent; }}
QProgressBar::chunk {{ background: {c['accent']}; border-radius: 4px; }}
"""


apply()
