"""v5.9.4 - run from source under the name JARVIS.exe instead of pythonw.exe.

Windows names a process after its .exe file, so Task Manager showed "pythonw.exe". In the .venv, Scripts\\pythonw.exe is only a small
launcher, so a copy of it called JARVIS.exe works the same and Task Manager lists JARVIS.exe instead. (The interpreter it starts can still
show up under it as a child process. Only the real build from build_exe.bat is a single JARVIS.exe with its own icon and description.)"""
import os
import shutil
import sys

NAME = "JARVIS.exe"


def windowless_python() -> str:
    """The best command to start Jarvis without a console: JARVIS.exe (made here if needed), else pythonw.exe, else this Python."""
    exe = sys.executable
    if getattr(sys, "frozen", False) or sys.platform != "win32":
        return exe
    d, n = os.path.split(exe)
    if n.lower() == NAME.lower():
        return exe
    w = os.path.join(d, "pythonw.exe")
    if not os.path.exists(w):
        return exe
    if not _is_venv(d):
        return w                                    # never write into a system-wide Python install
    j = os.path.join(d, NAME)
    try:
        if not os.path.exists(j) or os.path.getsize(j) != os.path.getsize(w):
            shutil.copy2(w, j)
        return j
    except OSError:
        return w


def _is_venv(scripts_dir: str) -> bool:
    return os.path.exists(os.path.join(os.path.dirname(scripts_dir), "pyvenv.cfg"))
