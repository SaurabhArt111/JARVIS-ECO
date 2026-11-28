# -*- coding: utf-8 -*-
"""The security PIN that guards switches with real consequences (Wi-Fi, Bluetooth, hotspot, airplane mode).

* Only a salted PBKDF2 hash is stored (setting SecurityPin) - the PIN itself is never saved, logged or put in the chat history.
* 4-8 digits. Spoken PINs work too: "one two three four", "1 2 3 4", "oh five five nine".
* Three wrong tries lock it for five minutes.
"""
import hashlib
import hmac
import os
import re
import time

from Backend.core import Config

ITER = 120_000
MAX_TRIES, LOCK_S = 3, 300
_WORDS = {"zero": "0", "oh": "0", "o": "0", "one": "1", "won": "1", "two": "2", "to": "2", "too": "2", "three": "3", "four": "4", "for": "4", "five": "5",
          "six": "6", "seven": "7", "eight": "8", "ate": "8", "nine": "9"}
_state = {"fails": 0, "until": 0.0}


def digits(text: str) -> str:
    """The digits in a typed or spoken answer ("1 2 3 4", "one two three four", "my pin is 4321")."""
    toks = re.findall(r"\d+|[a-z]+", (text or "").lower())
    if any(t.isdigit() for t in toks):                       # typed or recognised as digits: only those count
        return "".join(t for t in toks if t.isdigit())
    strict = {"zero", "oh", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine"}
    if toks and all(t in _WORDS for t in toks):              # only number words: homophones ("to", "for") are digits too
        return "".join(_WORDS[t] for t in toks)
    return "".join(_WORDS[t] for t in toks if t in strict)


def valid(pin: str) -> bool:
    return bool(re.fullmatch(r"\d{4,8}", pin or ""))


def is_set() -> bool:
    return bool(Config.get("SecurityPin", "").startswith("pbkdf2$"))


def _hash(pin: str, salt: bytes, it: int = ITER) -> str:
    return hashlib.pbkdf2_hmac("sha256", pin.encode(), salt, it).hex()


def set_pin(new: str, current: str = "") -> tuple:
    """(ok, message). Changing or removing an existing PIN needs the current one."""
    if is_set() and not verify(current):
        return False, "The current PIN isn't right."
    if new == "":
        Config.save({"SecurityPin": ""})
        return True, "The PIN is removed - Jarvis won't switch radios until you set a new one."
    if not valid(new):
        return False, "Use 4 to 8 digits."
    salt = os.urandom(16)
    Config.save({"SecurityPin": f"pbkdf2${ITER}${salt.hex()}${_hash(new, salt)}"})
    _state.update(fails=0, until=0.0)
    return True, "PIN saved."


def locked_for() -> int:
    return max(0, int(_state["until"] - time.time()))


def verify(answer: str) -> bool:
    if not is_set() or locked_for():
        return False
    _, it, salt, h = Config.get("SecurityPin").split("$")
    ok = hmac.compare_digest(_hash(digits(answer), bytes.fromhex(salt), int(it)), h)
    if ok:
        _state.update(fails=0, until=0.0)
    else:
        _state["fails"] += 1
        if _state["fails"] >= MAX_TRIES:
            _state.update(fails=0, until=time.time() + LOCK_S)
    return ok
