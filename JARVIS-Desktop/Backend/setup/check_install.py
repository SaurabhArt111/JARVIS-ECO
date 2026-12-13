"""v5.9.4 - the last step of setup_desktop.bat. Each part is imported in its own Python process with a time limit, so one bad native
package (onnxruntime / sherpa-onnx can crash or hang Python while loading) can't stop the check without saying which part it was.
Exit code: 0 = the must-have parts work, 1 = a must-have part is broken. Optional parts only print a warning."""
import subprocess
import sys

CHECKS = [
    # (what the user sees, the import, must-have?, how to fix)
    ("Window toolkit (PyQt5)", "import PyQt5.QtWidgets", True, "pip install --force-reinstall PyQt5"),
    ("Phone link (websockets)", "import websockets", True, "pip install --force-reinstall websockets"),
    ("Encryption (cryptography)", "import cryptography.hazmat.primitives.ciphers.aead", True, "pip install --force-reinstall cryptography"),
    ("Offline voice engine (onnxruntime)", "import onnxruntime", False, "pip install --force-reinstall onnxruntime  (needs the Microsoft Visual C++ 2015-2022 Redistributable)"),
    ("Wake word / offline speech (sherpa-onnx)", "import sherpa_onnx", False, "pip install --force-reinstall sherpa-onnx"),
    ("Microphone (PyAudio)", "import pyaudio", False, "pip install PyAudio"),
    ("Phone nearby over Bluetooth (bleak)", "import bleak", False, "pip install bleak"),
    ("Windows location", "from winrt.windows.devices.geolocation import Geolocator", False, "pip install winrt-Windows.Devices.Geolocation"),
]


def main() -> int:
    broken = False
    for label, code, must, fix in CHECKS:
        try:
            r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=90)
            ok, why = r.returncode == 0, (r.stderr.strip().splitlines() or [f"exit code {r.returncode}"])[-1]
            if r.returncode not in (0, 1) and not r.stderr.strip():
                why = f"Python crashed while loading it (exit code {r.returncode})"
        except subprocess.TimeoutExpired:
            ok, why = False, "it hung for 90 s while loading"
        if ok:
            print(f"  OK       {label}")
            continue
        print(f"  {'FAILED ' if must else 'WARNING'}  {label}: {why[:160]}")
        print(f"           fix: .venv\\Scripts\\{fix}")
        broken |= must
    if broken:
        print("\n  A must-have part is broken (see FAILED above).")
    else:
        print("\n  All must-have parts work. Anything marked WARNING only turns off that one feature.")
    sys.stdout.flush()
    return 1 if broken else 0


if __name__ == "__main__":
    sys.exit(main())
