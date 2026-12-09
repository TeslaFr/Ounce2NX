"""Check first-run GUI setup with the Windows package's own Python."""
import argparse
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time


def close_window(pid):
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.EnumWindows.argtypes = [callback_type, wintypes.LPARAM]
    posted = []

    @callback_type
    def visit(window, _):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(window, ctypes.byref(owner))
        if owner.value == pid:
            title = ctypes.create_unicode_buffer(256)
            user32.GetWindowTextW(window, title, len(title))
            if title.value == "Ounce2NX":
                posted.append(bool(user32.PostMessageW(window, 0x0010, 0, 0)))  # WM_CLOSE
                return False
        return True
    user32.EnumWindows(visit, 0)
    return any(posted)


p = argparse.ArgumentParser(description=__doc__)
p.add_argument("package", type=Path)
p.add_argument("--out", type=Path, required=True)
p.add_argument("--software", action="store_true")
a = p.parse_args()
root, out = a.package.resolve(), a.out.resolve()
out.mkdir(parents=True, exist_ok=True)
shot = out / "windows.ppm"
shot.unlink(missing_ok=True)
payload = json.loads((root / "share/ounce2nx/payload/payload.json").read_text())
with tempfile.TemporaryDirectory(prefix="Ounce2NX GUI é ") as tmp:
    user = Path(tmp)
    script = user / "gui.txt"
    script.write_text("wait 1000\nshot windows\n")
    env = dict(os.environ, APPDATA=str(user / "roaming"), LOCALAPPDATA=str(user / "local"),
               O2N_UI_SCRIPT=str(script), O2N_UI_SHOTS=str(out))
    for key in ("O2N_GUI_REPO", "PYTHONHOME", "PYTHONPATH", "DOTNET_ROOT"):
        env.pop(key, None)
    for name in ("APPDATA", "LOCALAPPDATA"):
        Path(env[name]).mkdir()
    if a.software:
        env["O2N_SOFTWARE_RENDERING"] = "1"
    settings = user / "roaming/Ounce2NX/desktop.ini"
    data = user / "local/Ounce2NX"
    checkout = data / "checkouts" / (payload["repo"] + "-" + payload["commit"][:12])
    toolkit = checkout / "external/toolkit.json"
    python = data / "python" / payload["python"] / "python.exe"
    log_path = out / "gui.log"
    with log_path.open("w", encoding="utf-8") as log:
        process = subprocess.Popen([str(root / "Ounce2NX.exe"), "-d"], cwd=root, env=env,
                                   stdout=log, stderr=subprocess.STDOUT)
        ready = False
        try:
            deadline = time.monotonic() + 90
            while process.poll() is None and time.monotonic() < deadline:
                try:
                    selected = payload["commit"][:12] in settings.read_text(encoding="utf-8")
                    tools = json.loads(toolkit.read_text())
                    ready = selected and python.is_file() and tools.get("asset_sha256") == payload["toolkit_sha256"]
                except (OSError, ValueError):
                    ready = False
                if ready and shot.is_file() and close_window(process.pid):
                    break
                time.sleep(0.1)
            if not ready:
                raise RuntimeError("GUI did not finish installing/selecting its bundled payload (exit: " + str(process.poll()) + ")")
            code = process.wait(timeout=15)
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=15)
    text = log_path.read_text(encoding="utf-8", errors="replace")
    print(text)
    if code or not shot.is_file() or not shot.read_bytes().startswith(b"P6"):
        raise RuntimeError("GUI startup/screenshot/exit failed: " + str(code))
    if a.software and "sdl: GL Renderer: llvmpipe" not in text:
        raise RuntimeError("GUI did not select the bundled software renderer")
print("Windows GUI first-run payload installation, screenshot and exit: OK")
