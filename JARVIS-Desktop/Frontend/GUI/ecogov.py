# -*- coding: utf-8 -*-
"""Decides, a few times a minute, whether Jarvis is "in the background" (see Backend/core/Eco.py) and switches the process accordingly."""
from PyQt5.QtCore import QObject, QTimer

from Backend.core import Config, Eco

TICK_S = 4
TRIM_EVERY_S = 600           # while in the background, hand unused RAM back every 10 minutes


class EcoGovernor(QObject):
    def __init__(self, window_visible, island_busy, engine_busy, parent=None, tick_s=TICK_S, after_s=20.0):
        """The three callables answer: is a Jarvis window open? is the island doing something? is Jarvis listening / thinking / speaking?"""
        super().__init__(parent)
        self._win, self._isl, self._eng = window_visible, island_busy, engine_busy
        self.tick_s, self.after_s = tick_s, after_s
        self.idle_s = 0.0
        self.since_trim = 0.0
        self.background = False
        self._t = QTimer(self); self._t.setInterval(int(tick_s * 1000)); self._t.timeout.connect(self.tick)

    def start(self):
        Eco.tune_gc()
        self._t.start()

    def stop(self):
        self._t.stop()
        self._leave()

    def wake(self, *_):
        """Something happened (the wake word, a message, a window opened): full speed right now, not at the next tick."""
        self.idle_s = 0.0
        self._leave()

    def _leave(self):
        if self.background:
            self.background = False
            Eco.set_background(False)

    def tick(self):
        if not Config.flag("EcoMode", True):
            self.idle_s = 0.0
            self._leave()
            return
        try:
            busy = bool(self._win()) or bool(self._isl()) or bool(self._eng())
        except Exception:
            busy = True
        self.idle_s = 0.0 if busy else self.idle_s + self.tick_s
        want = Eco.should_be_background(False, False, False, self.idle_s, self.after_s) and not busy
        if want and not self.background:
            self.background = True
            self.since_trim = 0.0
            Eco.set_background(True)
            Eco.trim_memory()
        elif not want and self.background:
            self._leave()
        elif self.background:
            self.since_trim += self.tick_s
            if self.since_trim >= TRIM_EVERY_S:
                self.since_trim = 0.0
                Eco.trim_memory()
