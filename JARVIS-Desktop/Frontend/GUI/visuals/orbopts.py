# -*- coding: utf-8 -*-
"""Per-orb customisation. One schema describes every option of every orb, so the Customize page builds its controls from it
and each orb reads the same values (saved in Data/prefs.json). Changing a value updates every orb that is on screen
(Home page, Customize preview, the island) immediately through `bus.changed`.

    get("Glass")            -> {"look": "Sheets", "bubble": False, ...}   saved values merged over the defaults
    set("Glass", "bubble", True)
    reset("Glass")
    SCHEMA["Glass"]         -> list of option dicts: key, label, kind (choice | switch | slider | color), default, tip, options / lo, hi, unit
"""
from PyQt5.QtCore import QObject, pyqtSignal

from Backend.core import Prefs


class _Bus(QObject):
    changed = pyqtSignal(str)          # style name


bus = _Bus()


def _o(key, label, kind, default, tip="", **kw):
    d = {"key": key, "label": label, "kind": kind, "default": default, "tip": tip}
    d.update(kw)
    return d


COLOR_MODES = ["Accent", "Rainbow", "Custom"]

SCHEMA = {
    "Glass": [
        _o("look", "Light style", "choice", "Sheets", "Sheets: layered translucent glass ribbons with a rainbow edge (new). Classic: one white-hot band with RGB split.",
           options=["Sheets", "Classic"]),
        _o("bubble", "Glass bubble behind the ribbon", "switch", False, "A crystal bead with a coloured rim holds the ribbon. Off = the ribbon floats on its own."),
        _o("ribbon", "Ribbon shape", "choice", "Flow", "Flow: the free-flowing light band. Bars: a live equaliser. Line: one thin glowing wave.", options=["Flow", "Bars", "Line"]),
        _o("color", "Colour", "choice", "Accent", "Accent follows your app colour. Rainbow cycles through the spectrum.", options=COLOR_MODES),
        _o("custom", "Custom colour", "color", "#4C9BFF", "Used when Colour is Custom."),
        _o("glow", "Glow", "slider", 100, "How much light spills around the ribbon.", lo=0, hi=160, unit="%"),
        _o("thickness", "Ribbon thickness", "slider", 100, "", lo=50, hi=170, unit="%"),
        _o("speed", "Motion speed", "slider", 100, "", lo=40, hi=220, unit="%"),
        _o("fringe", "Rainbow edges", "switch", True, "The thin red / green / blue lines along the ribbon's edge."),
        _o("backdrop", "Dark glass card behind it", "switch", False, "Handy on very bright wallpapers or a light theme."),
    ],
    "Reactor": [
        _o("rings", "Rings", "slider", 3, "How many rotating rings surround the core.", lo=1, hi=3, unit=""),
        _o("ticks", "Tick marks", "switch", True),
        _o("bars", "Audio bars", "switch", True, "The ring of bars that dance to your voice."),
        _o("core", "Core", "choice", "Glow", "Glow: bright centre. Solid: flat disc. Hollow: just an outline.", options=["Glow", "Solid", "Hollow"]),
        _o("icon", "Icon in the core", "switch", True),
        _o("color", "Colour", "choice", "State", "State changes colour with what Jarvis is doing. Accent keeps your app colour.", options=["State", "Accent", "Custom"]),
        _o("custom", "Custom colour", "color", "#00D4FF"),
        _o("speed", "Spin speed", "slider", 100, "", lo=30, hi=220, unit="%"),
    ],
    "Particles": [
        _o("background", "Background", "choice", "Black", "Black: the original dark stage. Transparent: only the sphere. Theme: your app panel colour.", options=["Black", "Transparent", "Theme"]),
        _o("count", "Dots", "slider", 700, "More dots look denser but cost more power.", lo=200, hi=1200, unit=""),
        _o("dot", "Dot size", "slider", 100, "", lo=50, hi=220, unit="%"),
        _o("color", "Colour", "choice", "Accent", options=COLOR_MODES),
        _o("custom", "Custom colour", "color", "#7C5CFF"),
        _o("spin", "Spin speed", "slider", 100, "", lo=0, hi=300, unit="%"),
        _o("ring", "Equator ring", "switch", True),
        _o("orbiters", "Orbiting sparks", "switch", True),
        _o("bands", "Scanning glow bands", "switch", True),
        _o("status", "Show thinking text", "switch", True, "The cycling 'Analyzing context…' text while Jarvis thinks."),
    ],
    "Phosphor": [          # v5.9.2 - defaults are the shader's own (white light, size 200, distance 12, turbulence 49, brightness 176)
        _o("color", "Colour", "choice", "White", "White: the original phosphor light with its natural rainbow tint. Accent: your app colour.", options=["White", "Accent", "Custom"]),
        _o("custom", "Custom colour", "color", "#9BD8FF"),
        _o("background", "Background", "choice", "None", "None: only the glow, floating on the page. Black like the original, or your theme's colours.", options=["None", "Black", "Theme", "App"]),
        _o("size", "Ring size", "slider", 200, "", lo=20, hi=200, unit="%"),
        _o("distance", "Distance", "slider", 12, "How far away the ring sits - smaller is closer and bigger.", lo=2, hi=20, unit=""),
        _o("turbulence", "Turbulence", "slider", 49, "How much the light ripples and swirls.", lo=0, hi=200, unit="%"),
        _o("brightness", "Brightness", "slider", 176, "", lo=10, hi=400, unit="%"),
        _o("spectrum", "Spectrum", "slider", 100, "How far the colours spread (0 = one colour).", lo=0, hi=100, unit="%"),
        _o("speed", "Speed", "slider", 100, "", lo=0, hi=100, unit="%"),
    ],
    "Aura": [
        _o("palette", "Palette", "choice", "Accent", "", options=["Accent", "Aurora", "Sunset", "Ocean", "Neon", "Custom"]),
        _o("custom", "Custom colour", "color", "#FF6BD6"),
        _o("blobs", "Liquid layers", "slider", 4, "How many soft colour layers swirl inside the orb.", lo=2, hi=7, unit=""),
        _o("glow", "Glow", "slider", 100, "", lo=0, hi=170, unit="%"),
        _o("ripples", "Ripples", "switch", True, "Rings that spread out while listening and speaking."),
        _o("sparks", "Orbiting sparks", "switch", True, "Little lights circling the orb."),
        _o("shine", "Glass shine", "switch", True, "A soft highlight and rim, like a glass marble."),
        _o("icon", "Icon in the middle", "switch", True),
        _o("speed", "Motion speed", "slider", 100, "", lo=30, hi=220, unit="%"),
    ],
}

PALETTES = {                    # Aura palettes: (colour 1, colour 2, colour 3)
    "Aurora": ("#27F5B0", "#4C7CFF", "#C46BFF"),
    "Sunset": ("#FF7A45", "#FF3E8A", "#FFC857"),
    "Ocean": ("#18D2FF", "#2255FF", "#7CF7E1"),
    "Neon": ("#FF2BD6", "#2BE8FF", "#B6FF3A"),
}


def defaults(style: str) -> dict:
    return {o["key"]: o["default"] for o in SCHEMA.get(style, [])}


def get(style: str) -> dict:
    return Prefs.section(f"orb.{style}", defaults(style))


def set(style: str, key: str, value):                # noqa: A001
    Prefs.set(f"orb.{style}.{key}", value)
    bus.changed.emit(style)


def reset(style: str):
    Prefs.unset(f"orb.{style}")
    bus.changed.emit(style)


def is_default(style: str) -> bool:
    return get(style) == defaults(style)
