"""Run with the package's Windows Python; creates only a temporary test dir."""
import json
import importlib.util
import os
import runpy
import shutil
from pathlib import Path
import subprocess
import sys
import tempfile

root = Path(sys.argv[1]).resolve()
os.environ["PATH"] = r"C:\windows\system32;C:\windows"
os.environ.pop("PYTHONPATH", None)
os.environ.pop("PYTHONHOME", None)
os.environ.pop("DOTNET_ROOT", None)


def run(args, **kwargs):
    p = subprocess.run([str(x) for x in args], capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=120, **kwargs)
    if p.returncode:
        raise RuntimeError(f"{args[0]} returned {p.returncode}: {p.stdout}\n{p.stderr}")
    return p.stdout


# Match the AppImage's first-run installation into a separate data folder.
# Tests remain outside the desktop ZIP; only sources inside source.zip ship.
payload = root / "share/ounce2nx/payload"
installed = None
if (payload / "payload.json").is_file():
    spec = importlib.util.spec_from_file_location("o2n_fetch", root / "engine/o2n_fetch.py")
    fetch = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fetch)
    parent = Path(tempfile.mkdtemp(prefix="Ounce2NX install é "))
    installed = parent
    result = fetch.cmd_bundled([str(payload), str(parent)])
    root = Path(result["dir"])
    run([result["python"], "-I", "-c", "import lz4.block; from backports import zstd"])
    print("Bundled payload installation and installed Python: OK", flush=True)

import lz4.block
from backports import zstd
assert lz4.block.decompress(lz4.block.compress(b"Ounce2NX")) == b"Ounce2NX"
assert zstd.decompress(zstd.compress(b"Ounce2NX")) == b"Ounce2NX"
print("Python, lz4 and zstd: OK", flush=True)
shader = runpy.run_path(str(root / "tools/shaders/o2n_shbuild.py"))
opts = shader["Opts"](["--no-profile", "extract", "work"])
assert Path(opts.uam).is_file() and opts.uam.endswith(".exe")
print("Shader builder discovers packaged compiler: OK", flush=True)
run([root / "external/xlate/o2n_xlate.exe", "selftest"])
print("Translator self-test: OK", flush=True)
with tempfile.TemporaryDirectory(prefix="Ounce2NX accents é 漢 ") as tmp:
    work = Path(tmp)
    glsl = work / "compute test é.comp"
    glsl.write_text("#version 460\nlayout(local_size_x=64) in;\n"
                    "layout(std430,binding=0) buffer B { float v[]; };\n"
                    "void main() { v[gl_GlobalInvocationID.x] *= 2.0; }\n")
    run([root / "external/bin/o2n-uam.exe", "-s", "comp", "-o", work / "shader.dksh", glsl])
    assert (work / "shader.dksh").stat().st_size > 0
    want = json.loads((root / "tools/shaders/uam/changes.json").read_text())["changes"][-1]["id"]
    assert run([root / "external/bin/o2n-uam.exe", "--o2n-id"]).strip() == want
    print("Patched uam shader compilation and source identity: OK", flush=True)
    run([root / "external/bin/nacptool.exe", "--create", "Test", "Ounce2NX", "1.0",
         work / "control.nacp"])
    assert (work / "control.nacp").stat().st_size == 0x4000
    run([root / "external/bin/npdmtool.exe", root / "config/game.npdm.json", work / "main.npdm"])
    assert (work / "main.npdm").stat().st_size > 0
    print("nacptool and npdmtool: OK", flush=True)
    hbp = subprocess.run([str(root / "external/bin/hacbrewpack.exe"), "--help"], capture_output=True,
                         text=True, errors="replace", timeout=20)
    assert "Usage:" in hbp.stdout + hbp.stderr
    keys = work / "fake clés 漢.txt"
    keys.write_text("# Empty test file: no real keys\n")
    probe = subprocess.run([str(root / "external/bin/hacbrewpack.exe"), "--keyset", str(keys)],
                           cwd=work, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=20)
    assert "Loading '" in probe.stdout, probe.stdout + probe.stderr
    assert "Failed to convert" not in probe.stderr
    print("hacBrewPack opens Unicode keyset path: OK", flush=True)
    exefs, control = work / "exefs é 漢", work / "control é 漢"
    exefs.mkdir()
    control.mkdir()
    shutil.copyfile(root / "build/o2n-game.nso", exefs / "main")
    shutil.copyfile(work / "main.npdm", exefs / "main.npdm")
    shutil.copyfile(work / "control.nacp", control / "control.nacp")
    # Synthetic test values, never console keys. This verifies filesystem
    # handling using our own homebrew runtime; the NSP is not installable.
    keys.write_text("header_key = " + "01" * 32 + "\n"
                    "key_area_key_application_00 = " + "02" * 16 + "\n")
    run([root / "external/bin/hacbrewpack.exe", "-k", keys,
         "--titleid", "0100000000A2E000", "--exefsdir", exefs, "--controldir", control,
         "--noromfs", "--nologo", "--nspdir", work / "nsp é 漢",
         "--tempdir", work / "temp é 漢", "--ncadir", work / "nca é 漢",
         "--backupdir", work / "backup é 漢"], cwd=work)
    nsps = list((work / "nsp é 漢").glob("*.nsp"))
    assert len(nsps) == 1 and nsps[0].read_bytes()[:4] == b"PFS0"
    print("hacBrewPack NSP construction with synthetic keys and Unicode folders: OK", flush=True)
    doctor = run([sys.executable, "-I", "-X", "utf8", root / "tools/engine/o2n_engine.py",
                  "--repo", root, "doctor"])
    results = [json.loads(line) for line in doctor.splitlines()]
    result = next(row["data"] for row in results if row.get("t") == "result")
    checks = {row["id"]: row for row in result["checks"]}
    for name in ("python", "runtime", "settings_app", "hacbrewpack", "switch_tools",
                 "shader_tools", "shader_python", "dotnet"):
        assert checks.get(name, {}).get("status") == "ok", (name, checks.get(name))
    assert checks["dotnet"]["detail"] == "bundled"
    print("Engine diagnostics: required conversion tools OK", flush=True)
print("Windows package smoke tests: OK", flush=True)

if installed is not None:
    shutil.rmtree(installed)
