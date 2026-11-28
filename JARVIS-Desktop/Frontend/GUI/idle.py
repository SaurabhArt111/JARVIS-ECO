# -*- coding: utf-8 -*-
"""Timers that only run while the widget they animate can be seen.

A 25 Hz animation timer on a page nobody is looking at (another tab, the window in the tray, a minimised window) wakes the CPU 25 times a second
for nothing - on a laptop that is battery, everywhere it is a little lag. `gate(widget, *timers)` stops the timers whenever the widget is hidden
(Qt also hides every child when a parent is hidden or minimised) and starts the ones that were running again when it is shown.
"""
from PyQt5.QtCore import QEvent, QObject


class _Gate(QObject):
    def __init__(self, widget, timers, on_show=None):
        super().__init__(widget)
        self.widget, self.timers, self.on_show = widget, list(timers), on_show
        self.want = {id(t): t.isActive() for t in self.timers}
        widget.installEventFilter(self)
        if not widget.isVisible():
            for t in self.timers:
                t.stop()

    def eventFilter(self, obj, ev):
        if obj is self.widget:
            kind = ev.type()
            if kind == QEvent.Hide:
                for t in self.timers:
                    if t.isActive():
                        self.want[id(t)] = True
                    t.stop()
            elif kind == QEvent.Show:
                for t in self.timers:
                    if self.want.get(id(t)) and not t.isActive():
                        t.start()
                if self.on_show:
                    try:
                        self.on_show()
                    except Exception:
                        pass
        return False

    def keep(self, timer, on=True):
        """The code started / stopped `timer` by hand: remember that, so a later show does the right thing."""
        self.want[id(timer)] = bool(on)


def gate(widget, *timers, on_show=None):
    g = _Gate(widget, timers, on_show)
    widget._idle_gate = g
    return g
