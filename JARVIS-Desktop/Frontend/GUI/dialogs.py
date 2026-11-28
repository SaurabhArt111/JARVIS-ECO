# -*- coding: utf-8 -*-
"""Every window Jarvis opens for you - file pickers, the colour picker, the picture viewer - goes through here so they all look right.

* File open / save use the NATIVE Windows dialogs (familiar, readable, they follow your Windows theme). The Qt-drawn dialog used before
  inherited Jarvis's dark style and rendered its file list in unreadable pale grey.
* The colour picker is Qt's own (Windows' native one is dated), fully themed with the app colours.
* `dark_title_bar(window)` gives Jarvis's own top-level windows a dark title bar on Windows 10/11 when the app is dark.
"""
import os
import sys

from PyQt5.QtGui import QColor
from PyQt5.QtWidgets import QColorDialog, QFileDialog

from Frontend.GUI import theme


def dark_title_bar(widget):
    """Dark (or light) caption for a top-level window, matching the app theme. No-op away from Windows 10/11."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        hwnd = int(widget.winId())
        val = ctypes.c_int(1 if theme.dark else 0)
        for attr in (20, 19):                                # DWMWA_USE_IMMERSIVE_DARK_MODE (Windows 11 / 10 20H1+; older builds used 19)
            if ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(val), ctypes.sizeof(val)) == 0:
                break
    except Exception:
        pass


def _start(directory):
    d = directory or os.path.expanduser("~")
    return d if os.path.exists(d) or "." in os.path.basename(d) else os.path.expanduser("~")


def open_file(parent, title, directory="", filters="All files (*)") -> str:
    """Native 'open' dialog. Returns the chosen path or ''."""
    path, _ = QFileDialog.getOpenFileName(parent, title, _start(directory), filters)
    return path or ""


def save_file(parent, title, suggested="", filters="All files (*)") -> str:
    """Native 'save as' dialog (it asks before replacing an existing file). Returns the chosen path or ''."""
    path, _ = QFileDialog.getSaveFileName(parent, title, suggested or os.path.expanduser("~"), filters)
    return path or ""


def pick_color(parent, current="#4C9BFF", title="Choose a colour") -> str:
    """A themed colour picker; returns '#rrggbb' or '' when cancelled."""
    dlg = QColorDialog(QColor(current), parent)
    dlg.setWindowTitle(title)
    dlg.setOption(QColorDialog.DontUseNativeDialog, True)
    C = theme.C
    dlg.setStyleSheet(
        f"QDialog, QColorDialog {{ background: {C['bg']}; color: {C['text']}; }}"
        f"QLabel {{ color: {C['text']}; background: transparent; }}"
        f"QLineEdit, QSpinBox {{ background: {C['panel2']}; color: {C['text']}; border: 1px solid {C['border']}; border-radius: 8px; padding: 4px 8px; }}"
        f"QPushButton {{ background: {C['panel2']}; color: {C['text']}; border: 1px solid {C['border']}; border-radius: 14px; padding: 6px 16px; }}"
        f"QPushButton:hover {{ border-color: {C['accent']}; color: {C['accent']}; }}"
        f"QPushButton:default {{ background: {C['accent']}; color: white; border-color: {C['accent']}; }}")
    dark_title_bar(dlg)
    return dlg.selectedColor().name() if dlg.exec_() == QColorDialog.Accepted else ""
