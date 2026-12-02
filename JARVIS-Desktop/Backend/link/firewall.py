# -*- coding: utf-8 -*-
"""Windows Firewall rules for JARVIS Link: TCP 47800 (the phone connects here) and UDP 47801 (discovery).

Without them Windows silently drops the phone's connection when Jarvis runs as a packaged .exe or the "allow" prompt was dismissed - the phone then
shows "not connected" forever. allow() asks for administrator rights once (UAC) and adds port rules, which keep working after Jarvis is rebuilt or moved.
The rules are safe to open on every network profile: nothing works without a paired device's key.
"""
import subprocess
import sys

IS_WIN = sys.platform.startswith("win")
TCP_RULE = "JARVIS Link (TCP)"
UDP_RULE = "JARVIS Link discovery (UDP)"
_NOWIN = 0x08000000 if IS_WIN else 0


def status():
    """True = both rules exist, False = something is missing, None = not Windows / unknown."""
    if not IS_WIN:
        return None
    try:
        ok = True
        for name in (TCP_RULE, UDP_RULE):
            r = subprocess.run(["netsh", "advfirewall", "firewall", "show", "rule", f"name={name}"], capture_output=True, text=True,
                               timeout=8, creationflags=_NOWIN)
            ok = ok and r.returncode == 0 and "Enabled" in (r.stdout or "")
        return ok
    except Exception:
        return None


def commands(port: int = 47800) -> str:
    parts = []
    for name, proto, p in ((TCP_RULE, "TCP", port), (UDP_RULE, "UDP", 47801)):
        parts.append(f'netsh advfirewall firewall delete rule name="{name}"')
        parts.append(f'netsh advfirewall firewall add rule name="{name}" dir=in action=allow protocol={proto} localport={p} profile=any')
    return " & ".join(parts)


def allow(port: int = 47800) -> bool:
    """Shows the UAC prompt and adds the rules. True when the elevated command was started (the user may still say no)."""
    if not IS_WIN:
        return False
    try:
        import ctypes
        rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", "cmd.exe", f"/c {commands(port)}", None, 0)
        return int(rc) > 32
    except Exception:
        return False
