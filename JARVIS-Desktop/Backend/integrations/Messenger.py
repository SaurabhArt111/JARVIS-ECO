# -*- coding: utf-8 -*-
"""Send a WhatsApp / Telegram desktop message by driving the app's window - carefully.

The old scripts typed blindly. If the app had not opened, the text AND the Enter key went to whatever window was in front (a terminal,
for example, would have run it as a command). This module instead:

* opens the app, waits for ITS window, and brings it to the front;
* before EVERY keystroke checks that the app still has the focus - if not it refocuses once, then stops and says why;
* never types into terminals (Backend.core.Safety) and never touches the Windows folder;
* understands PyAutoGUI's emergency stop (mouse in the top-left corner of the screen): it moves the pointer to the middle first and,
  if the stop is triggered anyway, reports it in plain words instead of a traceback;
* types text with a paste, so accents and emoji work;
* reports what really happened. It cannot see delivery, so success means "I sent it", never "they received it".

    send("whatsapp" | "telegram", contact, message) -> (ok, message_for_the_user)
"""
import os
import subprocess
import sys
import time

from Backend.core import Safety
from Backend.system import WindowControl as WC
from Backend.core.Config import log

IS_WIN = sys.platform == "win32"

APPS = {
    "whatsapp": {"name": "WhatsApp", "launch": "whatsapp:", "tokens": ("whatsapp",), "open_wait": 12.0},
    "telegram": {"name": "Telegram", "launch": "tg://", "tokens": ("telegram",), "open_wait": 12.0},
}


class _Stop(Exception):
    """A step could not be done safely; the text is shown to the user."""


def _find_window(tokens):
    for w in WC.list_windows():
        hay = f"{w.process} {w.title}".lower()
        if any(t in hay for t in tokens) and not Safety.is_terminal_process(w.process):
            return w
    return None


def _foreground_ok(tokens) -> bool:
    proc, exe, cls, pid, title = WC.window_info(WC._user32().GetForegroundWindow() if hasattr(WC, "_user32") else _fg())
    return any(t in f"{proc} {title}".lower() for t in tokens) and not Safety.is_terminal_process(proc)


def _fg():
    import ctypes
    from Backend.core.Win32 import user32
    return user32.GetForegroundWindow()


def _ensure_focus(tokens, name):
    """The app must be in front before any key is sent; try once to bring it forward, otherwise stop."""
    if _foreground_ok(tokens):
        return
    w = _find_window(tokens)
    if w is not None:
        WC.focus(w.hwnd)
        time.sleep(0.4)
        if _foreground_ok(tokens):
            return
    raise _Stop(f"{name} isn't in front, so I stopped before typing anything (I never type into other windows). Open {name} and try again.")


def _paste(text: str):
    """Put text on the clipboard and paste it (works for any language / emoji)."""
    import pyautogui
    try:
        subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", "Set-Clipboard -Value ([Console]::In.ReadToEnd())"],
                       input=text, text=True, timeout=8, creationflags=0x08000000, check=True)
        pyautogui.hotkey("ctrl", "v")
    except Exception:
        pyautogui.write(text, interval=0.02)                         # plain typing as a fallback (ASCII only)


def _centre_the_pointer():
    """PyAutoGUI's emergency stop fires when the mouse sits in the top-left corner. Don't start from there."""
    import pyautogui
    try:
        x, y = pyautogui.position()
        if x <= 2 and y <= 2:
            w, h = pyautogui.size()
            pyautogui.moveTo(w // 2, h // 2, duration=0.15)
    except Exception:
        pass


def send(app: str, contact: str, message: str):
    app = (app or "whatsapp").lower()
    cfg = APPS.get(app)
    if cfg is None:
        return False, "I can message through WhatsApp or Telegram."
    contact, message = (contact or "").strip(), (message or "").strip()
    if not contact or not message:
        return False, "I need both who to message and what to say."
    if not IS_WIN:
        return False, "Messaging automation works on Windows only."
    try:
        import pyautogui
    except Exception:
        return False, "Messaging needs the 'pyautogui' package (pip install pyautogui)."
    name, tokens = cfg["name"], cfg["tokens"]
    try:
        pyautogui.FAILSAFE = True
        _centre_the_pointer()
        w = _find_window(tokens)
        if w is None:
            try:
                os.startfile(cfg["launch"])                          # noqa
            except Exception:
                return False, f"I couldn't open {name}. Is it installed?"
            end = time.time() + cfg["open_wait"]
            while time.time() < end and w is None:
                time.sleep(0.5)
                w = _find_window(tokens)
            if w is None:
                return False, f"{name} didn't open within {int(cfg['open_wait'])} seconds, so I didn't type anything."
            time.sleep(1.5)                                           # let it finish loading its chat list
        WC.focus(w.hwnd)
        time.sleep(0.6)

        _ensure_focus(tokens, name)
        pyautogui.hotkey("ctrl", "f")                                 # search for the contact
        time.sleep(0.8)
        _ensure_focus(tokens, name)
        _paste(contact)
        time.sleep(1.2)
        _ensure_focus(tokens, name)
        pyautogui.press("down")                                       # first match
        time.sleep(0.2)
        pyautogui.press("enter")                                      # open that chat
        time.sleep(1.0)
        _ensure_focus(tokens, name)
        _paste(message)
        time.sleep(0.4)
        _ensure_focus(tokens, name)
        pyautogui.press("enter")                                      # send
        log.info("sent a %s message to %r", name, contact)
        return True, f"I sent your {name} message to {contact}. (I can't see whether it was delivered.)"
    except _Stop as s:
        log.info("messaging stopped: %s", s)
        return False, str(s)
    except Exception as e:
        if e.__class__.__name__ == "FailSafeException":
            return False, ("I stopped because the mouse touched the top-left corner of the screen - that is PyAutoGUI's emergency brake. "
                           "Keep the pointer away from the corner while I type, then try again.")
        log.exception("messaging failed")
        return False, f"I couldn't send that ({e.__class__.__name__}). The details are in the log."
