# -*- coding: utf-8 -*-
from dataclasses import dataclass, field
from typing import Optional


@dataclass
class Result:
    """Outcome of any command. `card` drives rich UI (Dynamic Island / chat cards)."""
    text: str
    ok: bool = True
    icon: str = "check-circle"          # Feather icon name
    card: Optional[dict] = None
    speak: bool = True
    kind: str = "action"                # action | chat | error | blocked | info
    extra: dict = field(default_factory=dict)

    @staticmethod
    def error(text, icon="alert-triangle"):
        return Result(text, ok=False, icon=icon, kind="error")
