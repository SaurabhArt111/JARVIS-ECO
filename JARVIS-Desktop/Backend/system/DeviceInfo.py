# -*- coding: utf-8 -*-
"""Full device configuration report (OS, CPU, RAM, GPU, storage, displays, network, battery, audio, browsers)."""
import datetime
import json
import os
import platform
import re
import socket
import subprocess
import sys
import time

import psutil

from Backend.integrations import Browsers
from Backend.core import Config
from Backend.core.Config import DATA_DIR, log

IS_WIN = sys.platform == "win32"
_PS = r"""
$ErrorActionPreference='SilentlyContinue'
$o=[ordered]@{}
$o.cs=Get-CimInstance Win32_ComputerSystem | Select-Object Manufacturer,Model,SystemType,TotalPhysicalMemory
$o.os=Get-CimInstance Win32_OperatingSystem | Select-Object Caption,Version,BuildNumber,OSArchitecture,InstallDate,LastBootUpTime
$o.bios=Get-CimInstance Win32_BIOS | Select-Object Manufacturer,SMBIOSBIOSVersion,ReleaseDate
$o.board=Get-CimInstance Win32_BaseBoard | Select-Object Manufacturer,Product
$o.cpu=Get-CimInstance Win32_Processor | Select-Object Name,NumberOfCores,NumberOfLogicalProcessors,MaxClockSpeed,L3CacheSize
$o.gpu=Get-CimInstance Win32_VideoController | Select-Object Name,AdapterRAM,DriverVersion,CurrentRefreshRate,VideoModeDescription
$o.ram=Get-CimInstance Win32_PhysicalMemory | Select-Object Capacity,Speed,Manufacturer,ConfiguredClockSpeed
$o.disk=Get-CimInstance Win32_DiskDrive | Select-Object Model,Size,MediaType,InterfaceType
$o.audio=Get-CimInstance Win32_SoundDevice | Select-Object Name
$o | ConvertTo-Json -Depth 3 -Compress
"""


def _list(x):
    return x if isinstance(x, list) else ([x] if x else [])


def _gb(b):
    return round((b or 0) / 2**30, 1)


def _win_wmi():
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command", _PS], capture_output=True, text=True, timeout=30,
                           creationflags=0x08000000)
        return json.loads(r.stdout) if r.stdout.strip() else {}
    except Exception as e:
        log.info("device WMI query failed: %s", e)
        return {}


def _nvidia():
    try:
        r = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader,nounits"],
                           capture_output=True, text=True, timeout=3, creationflags=0x08000000 if IS_WIN else 0)
        out = []
        for line in r.stdout.strip().splitlines():
            n, mem, drv = [x.strip() for x in line.split(",")]
            out.append({"name": n, "vram_gb": round(float(mem) / 1024, 1), "driver": drv})
        return out
    except Exception:
        return []


def _cpu_name_fallback():
    try:
        if sys.platform.startswith("linux"):
            for line in open("/proc/cpuinfo", encoding="utf-8", errors="ignore"):
                if line.lower().startswith("model name"):
                    return line.split(":", 1)[1].strip()
    except Exception:
        pass
    return platform.processor() or platform.machine()


def collect() -> dict:
    """Blocking (about 1-3 s on Windows). Run it in a worker thread."""
    t0 = time.time()
    w = _win_wmi() if IS_WIN else {}
    cs, osr, bios, board = (w.get("cs") or {}), (w.get("os") or {}), (w.get("bios") or {}), (w.get("board") or {})
    vm, sw = psutil.virtual_memory(), psutil.swap_memory()
    freq = psutil.cpu_freq()
    cpu0 = (_list(w.get("cpu")) or [{}])[0]
    nv = _nvidia()

    info = {"generated": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"), "sections": {}}
    S = info["sections"]
    boot = datetime.datetime.fromtimestamp(psutil.boot_time())
    S["System"] = [
        ("Device", f"{cs.get('Manufacturer', '')} {cs.get('Model', '')}".strip() or platform.node()),
        ("Computer name", socket.gethostname()),
        ("Operating system", (osr.get("Caption") or f"{platform.system()} {platform.release()}").strip()),
        ("Version / build", f"{osr.get('Version', platform.version())}  (build {osr.get('BuildNumber', '-')})"),
        ("Architecture", osr.get("OSArchitecture") or platform.machine()),
        ("Motherboard", f"{board.get('Manufacturer', '')} {board.get('Product', '')}".strip() or "-"),
        ("BIOS", f"{bios.get('Manufacturer', '')} {bios.get('SMBIOSBIOSVersion', '')}".strip() or "-"),
        ("Uptime", str(datetime.datetime.now() - boot).split(".")[0]),
        ("Python", f"{platform.python_version()} ({platform.architecture()[0]})"),
    ]
    S["Processor"] = [
        ("Model", cpu0.get("Name", "").strip() or _cpu_name_fallback()),
        ("Cores / threads", f"{psutil.cpu_count(logical=False) or '-'} / {psutil.cpu_count()}"),
        ("Speed", ((f"{(cpu0.get('MaxClockSpeed') or (freq.max if freq else 0)) / 1000:.2f} GHz max" if (cpu0.get('MaxClockSpeed') or (freq.max if freq else 0)) else "") + (f"{', ' if (cpu0.get('MaxClockSpeed') or (freq.max if freq else 0)) else ''}{freq.current / 1000:.2f} GHz now" if freq else "")) or "-"),
        ("L3 cache", f"{round((cpu0.get('L3CacheSize') or 0) / 1024)} MB" if cpu0.get("L3CacheSize") else "-"),
        ("Load", f"{psutil.cpu_percent(0.2):.0f}%"),
    ]
    mods = _list(w.get("ram"))
    S["Memory"] = [
        ("Installed", f"{_gb(vm.total)} GB"),
        ("In use", f"{_gb(vm.used)} GB ({vm.percent:.0f}%)"),
        ("Available", f"{_gb(vm.available)} GB"),
        ("Page file / swap", f"{_gb(sw.total)} GB ({sw.percent:.0f}% used)"),
    ] + ([("Modules", ", ".join(f"{_gb(m.get('Capacity'))} GB @ {m.get('ConfiguredClockSpeed') or m.get('Speed') or '?'} MHz" for m in mods))] if mods else [])
    gpus = []
    for g in _list(w.get("gpu")):
        n = g.get("Name", "")
        vram = next((x["vram_gb"] for x in nv if x["name"].lower() in n.lower() or n.lower() in x["name"].lower()), None)
        if vram is None and g.get("AdapterRAM"):
            vram = _gb(g["AdapterRAM"]) if g["AdapterRAM"] < 2**32 - 1 else None     # WMI caps at 4 GB
        gpus.append((n, f"{'%.1f GB VRAM, ' % vram if vram else ''}driver {g.get('DriverVersion', '-')}"))
    S["Graphics"] = gpus or [(x["name"], f"{x['vram_gb']} GB VRAM, driver {x['driver']}") for x in nv] or [("GPU", "Not detected")]
    disks = []
    for p in psutil.disk_partitions(all=False):
        try:
            if "cdrom" in p.opts or not p.fstype or p.fstype in ("squashfs", "tmpfs", "overlay", "devtmpfs"):
                continue
            u = psutil.disk_usage(p.mountpoint)
            if u.total == 0:
                continue
            disks.append((p.mountpoint, f"{_gb(u.total)} GB {p.fstype} - {_gb(u.used)} GB used ({u.percent:.0f}%)"))
        except Exception:
            continue
    S["Storage"] = disks + [(f"Drive: {d.get('Model', '')}", f"{_gb(d.get('Size'))} GB {d.get('MediaType') or ''}".strip()) for d in _list(w.get("disk"))]
    try:
        from Backend.system import WindowControl as WC
        mons = WC.list_monitors()
    except Exception:
        mons = []
    S["Displays"] = [(m.label(), f"{m.w}x{m.h} @ {m.hz or '?'} Hz, scale {m.scale}%, position {m.x},{m.y}") for m in mons] or [("Displays", "Not available on this system")]
    net = []
    for name, addrs in psutil.net_if_addrs().items():
        ip4 = next((a.address for a in addrs if a.family == socket.AF_INET and not a.address.startswith("169.254")), None)
        st = psutil.net_if_stats().get(name)
        if ip4 and st and st.isup and not ip4.startswith("127."):
            net.append((name, f"{ip4}" + (f", {st.speed} Mbps" if st.speed else "")))
    S["Network"] = net or [("Network", "No active connection")]
    b = psutil.sensors_battery()
    S["Power"] = [("Battery", f"{b.percent:.0f}% - {'charging' if b.power_plugged else 'on battery'}" + (f", {int(b.secsleft // 60)} min left" if b.secsleft and b.secsleft > 0 and not b.power_plugged else "")
                   if b else "No battery (desktop)")]
    try:
        from Backend.voice import Audio
        ins = [n for _, n in Audio.list_input_devices()]
    except Exception:
        ins = []
    S["Audio"] = [(a.get("Name", ""), "output/input device") for a in _list(w.get("audio"))] + [("Microphones", ", ".join(ins) or "none detected")]
    S["Browsers"] = [(b["name"], "default" if b.get("default") else "installed") for b in Browsers.list_browsers()] or [("Browsers", "none detected")]
    info["ram_gb"], info["vram_gb"] = _gb(vm.total), max([x["vram_gb"] for x in nv] or [0])
    info["recommend"] = recommend_models(info["ram_gb"], info["vram_gb"])
    info["took"] = round(time.time() - t0, 1)
    return info


def recommend_models(ram_gb, vram_gb=0):
    """Pick local Ollama models that will run well on this machine."""
    eff = max(ram_gb * 0.6, vram_gb)
    if eff < 4:
        return {"tier": "Light", "models": ["llama3.2:1b", "qwen2.5:1.5b"], "note": "Small models only - answers will be basic. Cloud AI recommended."}
    if eff < 8:
        return {"tier": "Balanced", "models": ["llama3.2:3b", "qwen2.5:3b", "phi3:mini"], "note": "Good for everyday questions and simple tasks."}
    if eff < 14:
        return {"tier": "Strong", "models": ["llama3.1:8b", "qwen2.5:7b", "gemma2:9b"], "note": "Comfortable for chat and most commands."}
    return {"tier": "Powerful", "models": ["qwen2.5:14b", "llama3.1:8b", "gemma2:27b"], "note": "Your hardware can run large local models."}


def as_text(info: dict) -> str:
    lines = [f"Device report - {info['generated']}", ""]
    for sec, rows in info["sections"].items():
        lines.append(sec.upper())
        lines += [f"  {k}: {v}" for k, v in rows]
        lines.append("")
    r = info["recommend"]
    lines += ["LOCAL AI RECOMMENDATION", f"  {r['tier']}: {', '.join(r['models'])} - {r['note']}"]
    return "\n".join(lines)


def save_report(info: dict):
    """Save a NEW timestamped file (never overwrites)."""
    d = DATA_DIR / "Reports"
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"device_{datetime.datetime.now():%Y%m%d_%H%M%S}.txt"
    p.write_text(as_text(info), encoding="utf-8")
    return p


def summary(info: dict) -> str:
    S = info["sections"]
    g = lambda sec, key: next((v for k, v in S.get(sec, []) if k == key), "")
    gpu = S["Graphics"][0][0] if S.get("Graphics") else "no GPU detected"
    return (f"{g('System', 'Device')} running {g('System', 'Operating system')}. "
            f"{g('Processor', 'Model')} with {g('Processor', 'Cores / threads')} cores and threads, {g('Memory', 'Installed')} of RAM, "
            f"graphics: {gpu}, and {len(S.get('Displays', []))} display{'s' if len(S.get('Displays', [])) != 1 else ''}.")
