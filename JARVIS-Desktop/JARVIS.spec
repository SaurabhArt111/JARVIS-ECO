# -*- mode: python ; coding: utf-8 -*-
# Builds dist\JARVIS.exe (one file, no console).
#
#   python -m PyInstaller --noconfirm --clean JARVIS.spec      the build itself            (build_exe.bat does this)
#   python JARVIS.spec                                         writes auto-py-to-exe.json  (build_with_auto_py_to_exe.bat does this)
#
# * openwakeword, scikit-learn and SciPy are left out: Jarvis runs the wake word models with ONNX Runtime itself (Backend/voice/OnnxWake.py).
#   That removes about 150 MB and the build crash "Isolated subprocess crashed while importing package 'openwakeword'".
# * The AI engine, models and speech engine are NOT bundled - Jarvis downloads them (Local AI page); your settings and keys are never packed.
import importlib.util
import os

NAME = "JARVIS"
RESOURCES = ("Icons", "Graphics", "Voice")
# modules imported inside functions (PyInstaller can't see them): name them
HIDDEN = ["websockets.asyncio.server", "websockets.asyncio.client", "cryptography.hazmat.primitives.ciphers.aead",
          "Backend.link.linkmanager", "Backend.link.host", "Backend.link.store", "Backend.link.discovery", "Backend.link.ear",
          "Backend.link.location", "Backend.voice.Sherpa", "Backend.core.Crash", "Backend.core.Watchdog", "Backend.ai.Places"]
EXCLUDES = ["openwakeword", "sklearn", "scipy", "tflite_runtime", "matplotlib", "IPython", "pytest"]
HAS_PORCUPINE = importlib.util.find_spec("pvporcupine") is not None     # optional: Porcupine wake word (your access key), with its DLL
HAS_SHERPA = importlib.util.find_spec("sherpa_onnx") is not None        # the fast offline voice engine (its DLLs must travel with the exe)


def auto_py_to_exe_config(root):
    """The same settings for auto-py-to-exe (Settings > Configuration > Import Config From JSON File), with this folder's full paths."""
    p = lambda *a: os.path.join(root, *a).replace("\\", "/")              # noqa: E731
    sep = ";" if os.name == "nt" else ":"
    opts = [{"optionDest": "noconfirm", "value": True},
            {"optionDest": "filenames", "value": p("main.py")},
            {"optionDest": "onefile", "value": True},
            {"optionDest": "console", "value": False},
            {"optionDest": "icon_file", "value": p("Frontend", "Graphics", "Jarvis.ico")},
            {"optionDest": "name", "value": NAME},
            {"optionDest": "clean_build", "value": True},
            {"optionDest": "version_file", "value": p("version_info.txt")}]
    opts += [{"optionDest": "datas", "value": f"{p('Frontend', d)}{sep}Frontend/{d}/"} for d in RESOURCES]
    opts += [{"optionDest": "excludes", "value": m} for m in EXCLUDES]
    if HAS_PORCUPINE:
        opts.append({"optionDest": "collect_all", "value": "pvporcupine"})
    if HAS_SHERPA:
        opts.append({"optionDest": "collect_all", "value": "sherpa_onnx"})
    opts += [{"optionDest": "hiddenimports", "value": m} for m in HIDDEN]
    return {"version": "auto-py-to-exe-configuration_v1", "pyinstallerOptions": opts,
            "nonPyinstallerOptions": {"increaseRecursionLimit": True, "manualArguments": ""}}


if "SPECPATH" not in globals():                                          # run with plain Python: write the auto-py-to-exe settings
    import json
    here = os.path.dirname(os.path.abspath(__file__))
    out = os.path.join(here, "auto-py-to-exe.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(auto_py_to_exe_config(here), f, indent=2)
    print("Wrote", out)
else:                                                                    # run by PyInstaller: the build
    from PyInstaller.utils.hooks import collect_all

    ROOT = os.path.abspath(SPECPATH)
    datas = [(os.path.join(ROOT, "Frontend", d), os.path.join("Frontend", d)) for d in RESOURCES]
    binaries, hidden = [], []
    # JARVIS Link (phone <-> PC): imported inside functions, so name them for PyInstaller
    hidden += HIDDEN
    for pkg, present in (("pvporcupine", HAS_PORCUPINE), ("sherpa_onnx", HAS_SHERPA)):
        if present:
            d, b, h = collect_all(pkg)
            datas += d; binaries += b; hidden += h

    a = Analysis(
        [os.path.join(ROOT, "main.py")],
        pathex=[ROOT],
        binaries=binaries,
        datas=datas,
        hiddenimports=hidden,
        hookspath=[],
        runtime_hooks=[],
        excludes=EXCLUDES,
        noarchive=False,
    )
    pyz = PYZ(a.pure)
    exe = EXE(
        pyz, a.scripts, a.binaries, a.datas, [],
        name=NAME,
        debug=False, strip=False, upx=False, runtime_tmpdir=None,
        console=False,
        icon=os.path.join(ROOT, "Frontend", "Graphics", "Jarvis.ico"),
        version=os.path.join(ROOT, "version_info.txt"),
    )
