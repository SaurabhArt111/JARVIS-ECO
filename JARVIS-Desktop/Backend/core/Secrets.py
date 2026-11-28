# -*- coding: utf-8 -*-
"""Secrets (API keys, access tokens) are never kept in plain text on disk.

On Windows every secret in the settings file is sealed with DPAPI (CryptProtectData): only YOUR Windows account on THIS PC can open it - a copy of the
file on a USB stick, in a backup or in a cloud folder is useless to anybody else. The file stores "dpapi:<base64>"; Backend.core.Config seals values when
they are saved and opens them when they are read, so the rest of Jarvis never notices. Existing plain-text keys are sealed the first time Jarvis starts.
Off Windows (or if sealing fails) values stay as they are - nothing is ever lost.

`redact()` hides secrets in log lines and error texts (the logger uses it).
"""
import base64
import re
import sys

IS_WIN = sys.platform == "win32"
PREFIX = "dpapi:"
_ENTROPY = b"Jarvis.Assistant.Settings.v1"

_SECRET_NAME = re.compile(r"(api_?key|access_?key|_key|token|secret|password|passwd)$", re.I)      # (not "Hotkey" / "HotkeyType")
_PATTERNS = [re.compile(p) for p in (
    r"gsk_[A-Za-z0-9]{20,}", r"sk-[A-Za-z0-9_\-]{20,}", r"hf_[A-Za-z0-9]{20,}", r"AIza[0-9A-Za-z_\-]{30,}",
    r"(?i)bearer\s+[A-Za-z0-9._\-]{16,}", r"(?i)(api[_-]?key|token|secret|password)=([^&\s\"']{6,})")]


def is_secret_name(name: str) -> bool:
    return bool(_SECRET_NAME.search((name or "").strip()))


def is_sealed(value) -> bool:
    return isinstance(value, str) and value.startswith(PREFIX)


# ------------------------------------------------------------------------------------------------ the Windows backend
def _blob(data: bytes):
    import ctypes
    from ctypes import wintypes

    class BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]
    buf = ctypes.create_string_buffer(data, len(data))
    return BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf, BLOB


def _crypt(data: bytes, protect: bool) -> bytes:
    import ctypes
    crypt32, kernel32 = ctypes.WinDLL("crypt32", use_last_error=True), ctypes.WinDLL("kernel32")
    inb, keep1, BLOB = _blob(data)
    ent, keep2, _ = _blob(_ENTROPY)
    out = BLOB()
    fn = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    args = (ctypes.byref(inb), "Jarvis" if protect else None, ctypes.byref(ent), None, None, 1, ctypes.byref(out)) if protect else \
           (ctypes.byref(inb), None, ctypes.byref(ent), None, None, 1, ctypes.byref(out))          # 1 = CRYPTPROTECT_UI_FORBIDDEN
    if not fn(*args):
        raise OSError(ctypes.get_last_error() or -1, "DPAPI call failed")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        kernel32.LocalFree(out.pbData)
        del keep1, keep2


def _encrypt(data: bytes) -> bytes:
    return _crypt(data, True)


def _decrypt(data: bytes) -> bytes:
    return _crypt(data, False)


# ------------------------------------------------------------------------------------------------ public
def protect(value: str) -> str:
    """Seal a secret for storage. Empty values, already sealed values and non-Windows systems are returned unchanged."""
    if not value or is_sealed(value) or not IS_WIN:
        return value
    try:
        return PREFIX + base64.b64encode(_encrypt(value.encode("utf-8"))).decode("ascii")
    except Exception:
        return value


def unprotect(value: str) -> str:
    """Open a sealed secret. Anything not sealed is returned as it is. A value sealed by another account / PC cannot be opened: '' (re-enter the key)."""
    if not is_sealed(value):
        return value
    try:
        return _decrypt(base64.b64decode(value[len(PREFIX):])).decode("utf-8")
    except Exception:
        return ""


def redact(text: str, known=()) -> str:
    """Hide anything that looks like a key or token (and the exact secrets given in `known`) in a piece of text."""
    if not text:
        return text
    out = str(text)
    for k in known:
        if k and len(k) >= 8 and k in out:
            out = out.replace(k, "***")
    for p in _PATTERNS:
        out = p.sub(lambda m: (m.group(1) + "=***") if (m.lastindex or 0) >= 2 else "***", out)
    return out
