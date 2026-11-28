# -*- coding: utf-8 -*-
"""Build helper - only does something inside PyInstaller's helper process (build_exe.bat, auto-py-to-exe, plain pyinstaller alike).

While building, PyInstaller imports every package of the program in a helper process to find its DLLs, and it always imports PyQt5 FIRST.
On Windows, ONNX Runtime loaded after Qt crashes that process (exit code 3221225477, "Isolated subprocess crashed while importing package
'onnxruntime'"). PyInstaller puts this folder on the helper's PYTHONPATH, so Python loads this file at its start: ONNX Runtime is then
imported before Qt - the same order main.py uses when Jarvis runs. Anywhere else (running Jarvis, the built .exe) this file does nothing.
"""
import sys

if any(a.replace("\\", "/").endswith("PyInstaller/isolated/_child.py") for a in (getattr(sys, "argv", None) or [])[:1]):
    try:
        import onnxruntime  # noqa: F401
    except Exception:
        pass
