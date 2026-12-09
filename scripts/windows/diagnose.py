"""Capture Windows GUI startup output and the process exit status."""
import os
from pathlib import Path
import platform
import subprocess
import sys


def diagnose(root):
    root = Path(root).resolve()
    log_path = root / "ounce2nx-startup.log"
    with log_path.open("w", encoding="utf-8", buffering=1) as log:
        print("Ounce2NX Windows startup diagnostic", file=log)
        print("Windows: " + platform.platform(), file=log)
        print("Package: " + str(root), file=log)
        print("Python: " + sys.version.replace("\n", " "), file=log)
        for name in ("Ounce2NX.exe", "libgcc_s_seh-1.dll", "libstdc++-6.dll", "libwinpthread-1.dll",
                     "resources/font/font.ttf", "engine/o2n_fetch.py", "share/ounce2nx/payload/payload.json"):
            path = root / name
            print(name + (": present" if path.is_file() else ": MISSING"), file=log)
        if os.name == "nt":
            try:
                graphics = subprocess.run(
                    ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                     "Get-CimInstance Win32_VideoController | Select-Object Name,DriverVersion | Format-List"],
                    capture_output=True, timeout=15)
                # PowerShell emits OEM-encoded output when redirected.
                print(graphics.stdout.decode("utf-8", errors="replace"), file=log)
            except (OSError, subprocess.TimeoutExpired) as error:
                print("Graphics information unavailable: " + str(error), file=log)
        print("--- Application output ---", file=log, flush=True)
        try:
            result = subprocess.run([str(root / "Ounce2NX.exe"), "-d"], cwd=root,
                                    stdout=log, stderr=subprocess.STDOUT)
            code = result.returncode
            print(f"\nExit code: {code} (0x{code & 0xffffffff:08X})", file=log)
        except OSError as error:
            print("Cannot start Ounce2NX: " + str(error), file=log)
            code = 1
    print(log_path.read_text(encoding="utf-8", errors="replace"))
    print("Please share the contents of " + str(log_path))
    return code


if __name__ == "__main__":
    root = sys.argv[1] if len(sys.argv) > 1 else Path(__file__).resolve().parents[2]
    sys.exit(diagnose(root))
