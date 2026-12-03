# -*- coding: utf-8 -*-
"""Find out WHICH native code crashed Jarvis.

Python's faulthandler only shows "Windows fatal exception: access violation ... <invalid frame>" when the crash happens inside a DLL (a
driver, Qt, SDL/pygame, PortAudio, comtypes, ONNX Runtime ...): there is no Python frame to show. This module installs a last-chance
exception filter (SetUnhandledExceptionFilter) that runs after faulthandler and, before Windows ends the process:

* writes one line to Data/Logs/crash.log:   native crash: 0xC0000005 in Qt5Gui.dll+0x1a2b3c (thread 1234)
* writes a small minidump to Data/Logs/crashes/<time>.dmp (the last 3 are kept) - open it in Visual Studio / WinDbg, or send it in.

The watchdog (Backend/core/Watchdog.py) puts the module name in the crash report title, so the reports say "crashed in pycaw/comtypes"
instead of a bare 0xc0000005. Everything here is a no-op off Windows.
"""
import ctypes
import os
import sys
import time

IS_WIN = sys.platform == "win32"
_cb = None            # the filter callback must stay referenced for the life of the process
_fd = None            # crash.log opened once, written with os.write (no Python-level buffering in a dying process)
_dump_dir = None
_installed = False

EXCEPTION_CONTINUE_SEARCH = 0
MiniDumpNormal = 0x0
MiniDumpWithIndirectlyReferencedMemory = 0x40
MiniDumpWithThreadInfo = 0x1000
MiniDumpScanMemory = 0x10


def describe_code(code: int) -> str:
    return {0xC0000005: "access violation", 0xC00000FD: "stack overflow", 0xC0000374: "heap corruption",
            0xC0000409: "stack buffer overrun / fail-fast", 0xC000001D: "illegal instruction", 0x80000003: "breakpoint",
            0xC0000094: "integer divide by zero", 0xC0000602: "fail-fast"}.get(code & 0xFFFFFFFF, "exception")


def install(log_path, dump_dir) -> bool:
    """Call once on the main thread, after faulthandler.enable(). Returns True when the filter is active."""
    global _cb, _fd, _dump_dir, _installed
    if not IS_WIN or _installed:
        return _installed
    try:
        from ctypes import wintypes as wt
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)

        class EXCEPTION_RECORD(ctypes.Structure):
            pass
        EXCEPTION_RECORD._fields_ = [("ExceptionCode", wt.DWORD), ("ExceptionFlags", wt.DWORD),
                                     ("ExceptionRecord", ctypes.POINTER(EXCEPTION_RECORD)), ("ExceptionAddress", ctypes.c_void_p),
                                     ("NumberParameters", wt.DWORD), ("ExceptionInformation", ctypes.c_size_t * 15)]

        class EXCEPTION_POINTERS(ctypes.Structure):
            _fields_ = [("ExceptionRecord", ctypes.POINTER(EXCEPTION_RECORD)), ("ContextRecord", ctypes.c_void_p)]

        class MINIDUMP_EXCEPTION_INFORMATION(ctypes.Structure):
            _pack_ = 4
            _fields_ = [("ThreadId", wt.DWORD), ("ExceptionPointers", ctypes.POINTER(EXCEPTION_POINTERS)), ("ClientPointers", wt.BOOL)]

        k32.GetModuleHandleExW.argtypes = [wt.DWORD, ctypes.c_void_p, ctypes.POINTER(wt.HMODULE)]
        k32.GetModuleFileNameW.argtypes = [wt.HMODULE, wt.LPWSTR, wt.DWORD]
        k32.GetCurrentProcess.restype = wt.HANDLE
        k32.GetCurrentThreadId.restype = wt.DWORD
        k32.CreateFileW.restype = wt.HANDLE
        k32.CreateFileW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.c_void_p, wt.DWORD, wt.DWORD, wt.HANDLE]
        k32.CloseHandle.argtypes = [wt.HANDLE]
        try:
            dbghelp = ctypes.WinDLL("dbghelp")
            dbghelp.MiniDumpWriteDump.argtypes = [wt.HANDLE, wt.DWORD, wt.HANDLE, wt.DWORD, ctypes.POINTER(MINIDUMP_EXCEPTION_INFORMATION),
                                                  ctypes.c_void_p, ctypes.c_void_p]
        except OSError:
            dbghelp = None

        _fd = os.open(str(log_path), os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_BINARY", 0))
        _dump_dir = str(dump_dir)
        os.makedirs(_dump_dir, exist_ok=True)
        name_buf = ctypes.create_unicode_buffer(520)          # allocated now: nothing big is allocated inside the filter
        pid = os.getpid()

        FILTER = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.POINTER(EXCEPTION_POINTERS))

        def _filter(ptrs):
            try:
                rec = ptrs.contents.ExceptionRecord.contents
                code = rec.ExceptionCode & 0xFFFFFFFF
                addr = rec.ExceptionAddress or 0
                hmod = wt.HMODULE()
                module, offset = "unknown module", addr
                # GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS (4) | UNCHANGED_REFCOUNT (2)
                if addr and k32.GetModuleHandleExW(6, ctypes.c_void_p(addr), ctypes.byref(hmod)) and hmod.value:
                    n = k32.GetModuleFileNameW(hmod, name_buf, 520)
                    module = os.path.basename(name_buf.value[:n]) if n else "unknown module"
                    offset = addr - hmod.value
                tid = k32.GetCurrentThreadId()
                line = (f"native crash: 0x{code:08X} ({describe_code(code)}) in {module}+0x{offset:x} (thread {tid})\n").encode("utf-8", "replace")
                try:
                    os.write(_fd, line)
                except Exception:
                    pass
                if dbghelp is not None:
                    path = os.path.join(_dump_dir, time.strftime("%Y%m%d-%H%M%S") + ".dmp")
                    h = k32.CreateFileW(path, 0x40000000, 0, None, 2, 0x80, None)   # GENERIC_WRITE, CREATE_ALWAYS, NORMAL
                    if h and h != wt.HANDLE(-1).value:
                        info = MINIDUMP_EXCEPTION_INFORMATION(tid, ptrs, False)
                        dbghelp.MiniDumpWriteDump(k32.GetCurrentProcess(), pid, h,
                                                  MiniDumpWithIndirectlyReferencedMemory | MiniDumpScanMemory | MiniDumpWithThreadInfo,
                                                  ctypes.byref(info), None, None)
                        k32.CloseHandle(h)
            except Exception:
                pass
            return EXCEPTION_CONTINUE_SEARCH                     # let Windows end the process with the real exit code

        _cb = FILTER(_filter)
        k32.SetUnhandledExceptionFilter.argtypes = [ctypes.c_void_p]
        k32.SetUnhandledExceptionFilter(ctypes.cast(_cb, ctypes.c_void_p))
        _prune()
        _installed = True
    except Exception:
        _installed = False
    return _installed


def _prune(keep: int = 3):
    try:
        dumps = sorted(f for f in os.listdir(_dump_dir) if f.endswith(".dmp"))
        for f in dumps[:-keep]:
            os.remove(os.path.join(_dump_dir, f))
    except Exception:
        pass


def last_session(crash_log_text: str) -> str:
    """Only the newest session of crash.log (the old ones are history, not this crash)."""
    marker = "===== session started"
    i = crash_log_text.rfind(marker)
    return crash_log_text[i:].strip() if i >= 0 else crash_log_text.strip()


def culprit(session_text: str) -> str:
    """'Qt5Gui.dll+0x1a2b' from a session's 'native crash:' line, or ''."""
    for line in reversed(session_text.splitlines()):
        if line.startswith("native crash:") and " in " in line:
            return line.split(" in ", 1)[1].split(" (thread", 1)[0].strip()
    return ""
