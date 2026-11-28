# -*- coding: utf-8 -*-
"""Wi-Fi, Bluetooth, mobile hotspot and airplane mode - switched through Windows' own radio APIs (no extra packages).

    state()                    -> {"wifi": "on"|"off"|"none", "bluetooth": ..., "hotspot": "on"|"off"|"unavailable", "airplane": bool}
    set_radio("wifi", False)   -> (ok, message)
    set_hotspot(True)          -> (ok, message)
    set_airplane(True)         -> (ok, message)     all radios off, and the ones that were on come back when it is switched off again

The work is done by Windows PowerShell 5.1 calling the WinRT classes Windows.Devices.Radios.Radio (the same switches as the Action Center)
and NetworkOperatorTetheringManager (mobile hotspot). Changing any of them needs the user's PIN first - see Backend/core/Pin.py and the
`radio` tool. Windows has no public switch for airplane mode itself, so "airplane mode" turns every radio off (which is what it does).
"""
import base64
import json
import subprocess
import sys

from Backend.core import Config
from Backend.core.Config import log

IS_WIN = sys.platform == "win32"
KINDS = {"wifi": "WiFi", "bluetooth": "Bluetooth", "mobile": "MobileBroadband"}
NAMES = {"wifi": "Wi-Fi", "bluetooth": "Bluetooth", "hotspot": "Mobile hotspot", "airplane": "Airplane mode", "mobile": "Mobile data"}

_PRELUDE = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asTask = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' } | Select-Object -First 1
function Await($op, [Type]$t) { $task = $asTask.MakeGenericMethod($t).Invoke($null, @($op)); $task.Wait(-1) | Out-Null; $task.Result }
"""
_RADIOS = _PRELUDE + r"""
[Windows.Devices.Radios.Radio,Windows.System.Devices,ContentType=WindowsRuntime] | Out-Null
[Windows.Devices.Radios.RadioAccessStatus,Windows.System.Devices,ContentType=WindowsRuntime] | Out-Null
$null = Await ([Windows.Devices.Radios.Radio]::RequestAccessAsync()) ([Windows.Devices.Radios.RadioAccessStatus])
$radios = Await ([Windows.Devices.Radios.Radio]::GetRadiosAsync()) ([System.Collections.Generic.IReadOnlyList[Windows.Devices.Radios.Radio]])
"""
_HOTSPOT = _PRELUDE + r"""
[Windows.Networking.Connectivity.NetworkInformation,Windows.Networking.Connectivity,ContentType=WindowsRuntime] | Out-Null
[Windows.Networking.NetworkOperators.NetworkOperatorTetheringManager,Windows.Networking.NetworkOperators,ContentType=WindowsRuntime] | Out-Null
[Windows.Networking.NetworkOperators.NetworkOperatorTetheringOperationResult,Windows.Networking.NetworkOperators,ContentType=WindowsRuntime] | Out-Null
$p = [Windows.Networking.Connectivity.NetworkInformation]::GetInternetConnectionProfile()
if ($p -eq $null) { @{ok=$false; state='unavailable'; why='no internet connection to share'} | ConvertTo-Json -Compress; exit }
$tm = [Windows.Networking.NetworkOperators.NetworkOperatorTetheringManager]::CreateFromConnectionProfile($p)
"""


class RadioError(Exception):
    pass


def _run(script: str, timeout=30) -> dict:
    """Run a PowerShell script (passed encoded, so no quoting problems) and read the JSON it prints last."""
    if not IS_WIN:
        raise RadioError("Switching radios works on Windows only.")
    enc = base64.b64encode(script.encode("utf-16-le")).decode()
    try:
        p = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-EncodedCommand", enc],
                           capture_output=True, text=True, timeout=timeout, creationflags=0x08000000)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise RadioError(f"Windows didn't answer ({e.__class__.__name__}).")
    lines = [l for l in (p.stdout or "").splitlines() if l.strip().startswith(("{", "["))]
    if not lines:
        log.info("radio script failed: %s", (p.stderr or "")[-300:])
        raise RadioError("Windows refused the request." if "Access" in (p.stderr or "") else "That didn't work on this PC.")
    return json.loads(lines[-1])


def state() -> dict:
    out = {"wifi": "none", "bluetooth": "none", "mobile": "none", "hotspot": "unavailable", "airplane": False}
    try:
        rows = _run(_RADIOS + r"""
@($radios | ForEach-Object { @{kind = "$($_.Kind)"; state = "$($_.State)"; name = $_.Name} }) | ConvertTo-Json -Compress
""")
        if isinstance(rows, dict):
            rows = [rows]
        for key, kind in KINDS.items():
            st = [r["state"] for r in rows if r.get("kind") == kind]
            if st:
                out[key] = "on" if "On" in st else "off"
        present = [out[k] for k in KINDS if out[k] != "none"]
        out["airplane"] = bool(present) and all(s == "off" for s in present)
    except RadioError:
        pass
    try:
        h = _run(_HOTSPOT + r"""@{ok=$true; state = "$($tm.TetheringOperationalState)"} | ConvertTo-Json -Compress""")
        out["hotspot"] = {"On": "on", "Off": "off", "InTransition": "on"}.get(h.get("state"), "unavailable")
    except RadioError:
        pass
    return out


def set_radio(kind: str, on: bool) -> tuple:
    if kind not in KINDS:
        return False, f"I can't switch {kind}."
    want = "On" if on else "Off"
    try:
        r = _run(_RADIOS + r"""
$r = @($radios | Where-Object { "$($_.Kind)" -eq '%s' })
if ($r.Count -eq 0) { @{ok=$false; why='none'} | ConvertTo-Json -Compress; exit }
$res = @(); foreach ($x in $r) { $res += "$(Await ($x.SetStateAsync('%s')) ([Windows.Devices.Radios.RadioAccessStatus]))" }
@{ok = -not ($res | Where-Object { $_ -ne 'Allowed' }); why = ($res -join ',')} | ConvertTo-Json -Compress
""" % (KINDS[kind], want))
    except RadioError as e:
        return False, str(e)
    name = NAMES[kind]
    if r.get("why") == "none":
        return False, f"This PC has no {name}."
    if not r.get("ok"):
        return False, f"Windows didn't allow switching {name} ({r.get('why')}). Try the switch in the Action Center."
    return True, f"{name} is {'on' if on else 'off'}."


def set_hotspot(on: bool) -> tuple:
    try:
        r = _run(_HOTSPOT + (r"""
$r = Await ($tm.StartTetheringAsync()) ([Windows.Networking.NetworkOperators.NetworkOperatorTetheringOperationResult])
@{ok = ("$($r.Status)" -eq 'Success'); why = "$($r.Status) $($r.AdditionalErrorMessage)"} | ConvertTo-Json -Compress
""" if on else r"""
$r = Await ($tm.StopTetheringAsync()) ([Windows.Networking.NetworkOperators.NetworkOperatorTetheringOperationResult])
@{ok = ("$($r.Status)" -eq 'Success'); why = "$($r.Status)"} | ConvertTo-Json -Compress
"""), timeout=45)
    except RadioError as e:
        return False, str(e)
    if not r.get("ok"):
        return False, f"The mobile hotspot didn't {'start' if on else 'stop'}: {r.get('why', '').strip() or 'Windows refused'}."
    return True, f"Mobile hotspot is {'on' if on else 'off'}."


def set_airplane(on: bool) -> tuple:
    """Airplane mode = every radio off. Switching it off brings back the radios that were on before."""
    if on:
        st = state()
        were = [k for k in KINDS if st.get(k) == "on"]
        Config.save({"RadiosBeforeAirplane": ",".join(were)})
        bad = [NAMES[k] for k in were if not set_radio(k, False)[0]]
        if bad:
            return False, f"Couldn't switch off {', '.join(bad)}."
        return True, "Airplane mode is on - every radio is off."
    back = [k for k in Config.get("RadiosBeforeAirplane", "wifi,bluetooth").split(",") if k in KINDS] or ["wifi"]
    bad = [NAMES[k] for k in back if not set_radio(k, True)[0]]
    Config.save({"RadiosBeforeAirplane": ""})
    if bad:
        return False, f"Couldn't switch {', '.join(bad)} back on."
    return True, "Airplane mode is off - " + " and ".join(NAMES[k] for k in back) + (" is" if len(back) == 1 else " are") + " back on."


def switch(radio: str, on: bool) -> tuple:
    if radio == "hotspot":
        return set_hotspot(on)
    if radio == "airplane":
        return set_airplane(on)
    return set_radio(radio, on)


def normalise(name: str) -> str:
    n = (name or "").lower().replace("-", "").replace(" ", "")
    return {"wifi": "wifi", "wlan": "wifi", "wireless": "wifi", "internet": "wifi", "bluetooth": "bluetooth", "bt": "bluetooth", "hotspot": "hotspot",
            "mobilehotspot": "hotspot", "tethering": "hotspot", "airplane": "airplane", "airplanemode": "airplane", "flightmode": "airplane",
            "aeroplanemode": "airplane", "aeroplane": "airplane", "flight": "airplane"}.get(n, "")
