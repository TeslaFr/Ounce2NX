#!/usr/bin/env python3
"""Build a portable Windows x64 Ounce2NX on Linux. No system installations.

Usage: scripts/build-windows.sh [--check] [--jobs N] [--software-renderer]
Outputs: build/windows/Ounce2NX-windows-x86_64/ and its .zip.
The ZIP contains the current local source, including uncommitted changes.
"""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / "build/windows"
CACHE = ROOT / "external/windows"
PACKAGE = WORK / "Ounce2NX-windows-x86_64"
CROSS = "x86_64-w64-mingw32-"
UAM_COMMIT = "5a5afc2bae8b55409ab36ba45be63fcb73f68993"
HBP_COMMIT = "1a5f378c1b5747c603f4a50a4a97d86cc7c05fd4"
SWITCH_TOOLS_COMMIT = "22756068dd0ed6ff9734c59cb4f99ebd3f62555b"  # 1.13.1
MBED_SHA = "294871ab1864a65d0b74325e9219d5bcd6e91c34a3c59270c357bb9ae4d5c393"
PY_NAME = "cpython-3.12.16+20261026-x86_64-pc-windows-msvc-install_only.tar.gz"
PY_SHA = "590dfcbe3a34c07301e6332e13e2188b98655cd072b08afa45a7998dc4c22bc5"
MESA_FILE = "mesa3d-26.3.1-release-msvc.7z"
MESA_SHA = "64e84cf13d67dd354640bf443ed0445e6a83afd06a5729f0750b3744d633b3f1"
# Same release as the current tree. Verify the manifest AND build inputs before reuse.
SWITCH_RELEASE = "v0.1.3"
SWITCH_SHA = "41af88a92cd93c41ee132e3fb2597a7bb4b28439595071347e1e1e0c740f3629"
SWITCH_INPUTS = ["src/runtime", "src/game", "src/common", "src/settings", "src/borealis_notify",
                 "include", "app", "config", "third_party/libvpx", "third_party/deko3d",
                 "scripts/build-settings.sh", "scripts/fetch-borealis.sh",
                 "scripts/build-shader-tools.sh", "tools/shaders/uam"]
SYSTEM_DLLS = set("""advapi32 avrt bcrypt bcryptprimitives cabinet cfgmgr32 clbcatq comctl32
comdlg32 crypt32 cryptbase cryptsp d3d9 d3d11 d3d12 d3dcompiler_47 dbghelp dnsapi dsound
 dwmapi dxgi dxva2 gdi32 hid imm32 iphlpapi kernel32 kernelbase mf mfplat mfreadwrite
 mfuuid mmdevapi mpr msi msvcrt mswsock ncrypt netapi32 normaliz ntdll ole32 oleacc oleaut32
 opengl32 powrprof propsys psapi rpcrt4 secur32 setupapi shcore shell32 shlwapi ucrtbase
 user32 userenv sspicli usp10 uxtheme version winhttp wininet winmm winspool wintrust wlanapi
 wldap32 ws2_32 wtsapi32 xinput1_4 xinput9_1_0""".split())


def run(args, cwd=ROOT, capture=False, **kwargs):
    args = [str(x) for x in args]
    if not capture:
        print("+ " + " ".join(args), flush=True)
    result = subprocess.run(args, cwd=cwd, check=True, text=True,
                            stdout=subprocess.PIPE if capture else None, **kwargs)
    return result.stdout.strip() if capture else ""


def sha256(path):
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def download(url, dest, digest):
    dest = Path(dest)
    if dest.is_file() and sha256(dest) == digest:
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    try:
        run(["curl", "-fsSL", "--retry", "3", "--connect-timeout", "20",
             "--speed-limit", "1024", "--speed-time", "60", "-o", part, url])
        if sha256(part) != digest:
            raise RuntimeError("SHA-256 mismatch: " + dest.name)
        os.replace(part, dest)
    finally:
        part.unlink(missing_ok=True)
    return dest


def checkout(name, url, commit):
    dest = CACHE / name
    if not (dest / ".git").exists():
        run(["git", "init", "-q", dest])
        run(["git", "remote", "add", "origin", url], cwd=dest)
    probe = subprocess.run(["git", "rev-parse", "--verify", "HEAD"], cwd=dest,
                           capture_output=True, text=True)
    head = probe.stdout.strip() if probe.returncode == 0 else ""
    # Detached source caches are owned by this builder. Avoid resetting an
    # already patched checkout on every invocation (preserves incremental builds).
    if head != commit:
        run(["git", "fetch", "--depth", "1", "origin", commit], cwd=dest)
        run(["git", "checkout", "--detach", "-f", commit], cwd=dest)
    return dest


def copy_snapshot(root, dest):
    root, dest = Path(root), Path(dest)
    names = subprocess.check_output(["git", "-C", root, "ls-files", "-z", "--cached",
                                     "--others", "--exclude-standard"]).decode().split("\0")
    hashes = {}
    for name in sorted(set(names) - {""}):
        if name.startswith((".git", "build/", "external/", "private/", "docs/superpowers/")):
            continue
        src = root / name
        if not src.is_file():
            continue
        dst = dest / name
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        hashes[name] = sha256(dst)
    return hashes


def dll_imports(path):
    result = run([CROSS + "objdump", "-p", path], capture=True)
    if "pei-x86-64" not in result:
        # AnyCPU .NET assemblies use PE32 headers, but are loaded by the
        # bundled x64 CLR. A native PE32 DLL would be an architecture error.
        clr = re.search(r"Entry e\s+([0-9a-fA-F]+)\s+\S+\s+CLR Runtime Header", result)
        if "pei-i386" in result and clr and int(clr.group(1), 16):
            return []
        raise RuntimeError("Not a Windows x64 PE file: " + str(path))
    return re.findall(r"DLL Name:\s*(\S+)", result)


def bundle_dlls(folder, search):
    """Resolve every PE import recursively, copying runtimes beside consumers."""
    folder = Path(folder)
    available = {}
    for directory in search:
        if Path(directory).is_dir():
            available.update({p.name.lower(): p for p in Path(directory).glob("*.dll")})
    pending = list(folder.glob("*.exe")) + list(folder.glob("*.dll")) + list(folder.glob("*.pyd"))
    seen = set()
    while pending:
        binary = pending.pop()
        if binary.name.lower() in seen:
            continue
        seen.add(binary.name.lower())
        local = {p.name.lower(): p for p in folder.iterdir() if p.is_file()}
        for name in dll_imports(binary):
            lower = name.lower()
            if lower.startswith(("api-ms-win-", "ext-ms-win-")) or lower.removesuffix(".dll") in SYSTEM_DLLS:
                continue
            if lower in local:
                pending.append(local[lower])
            elif lower in available:
                target = folder / available[lower].name
                shutil.copy2(available[lower], target)
                pending.append(target)
            else:
                raise RuntimeError(f"{binary.name} requires missing DLL {name}")


def prerequisites():
    packages = {CROSS + "g++": "mingw-w64-gcc", "cmake": "cmake", "ninja": "ninja",
                "meson": "meson", "dotnet": "dotnet-sdk", "bison": "bison", "flex": "flex",
                "git": "git", "make": "make", "curl": "curl"}
    missing = {pkg for tool, pkg in packages.items() if not shutil.which(tool)}
    try:
        import mako  # noqa: F401
    except ImportError:
        missing.add("python-mako")
    if missing:
        raise RuntimeError("Missing build dependencies. On Arch/Garuda run:\n  sudo pacman -Syu --needed " + " ".join(sorted(missing)))
    if not re.search(r"(?m)^10\.", run(["dotnet", "--list-sdks"], capture=True)):
        raise RuntimeError("The .NET 10 SDK is required (pacman: dotnet-sdk)")


def cmake_build(source, build, jobs, *options):
    run(["cmake", "-S", source, "-B", build, "-G", "Ninja", "-DCMAKE_BUILD_TYPE=Release",
         "-DCMAKE_TOOLCHAIN_FILE=" + str(ROOT / "scripts/windows/mingw.cmake"),
         "-DCMAKE_POLICY_VERSION_MINIMUM=3.5", *options])
    run(["cmake", "--build", build, "--parallel", jobs])


def build_native(jobs):
    resource = WORK / "utf8-res.o"
    rc = WORK / "utf8.rc"
    rc.write_text('1 24 "' + str(ROOT / "scripts/windows/utf8.manifest") + '"\n')
    run([CROSS + "windres", rc, "-o", resource])
    for script in ("fetch-borealis.sh", "fetch-pfd.sh", "fetch-fonts.sh"):
        run(["bash", ROOT / "scripts" / script])
    run(["git", "-C", ROOT / "external/borealis", "submodule", "update", "--init", "--depth", "1",
         "library/lib/extern/SDL"])
    cmake_build(ROOT / "src/gui", WORK / "gui", jobs, "-DO2N_GUI_SYSTEM_SDL2=OFF",
                "-DPython3_EXECUTABLE=" + sys.executable, "-DUSE_STD_THREAD=ON", "-DSDL_AUDIO=OFF")

    uam = checkout("uam", "https://github.com/devkitPro/uam", UAM_COMMIT)
    patch = ROOT / "tools/shaders/uam/o2n-uam.patch"
    patch_id = sha256(patch)
    if not (uam / ".o2n-patch").is_file() or (uam / ".o2n-patch").read_text() != patch_id:
        run(["git", "reset", "--hard", UAM_COMMIT], cwd=uam)
        run(["git", "apply", patch], cwd=uam)
        (uam / ".o2n-patch").write_text(patch_id)
    # Upstream's distutils was removed in Python 3.12. Mako's own version
    # suffices; no extra setuptools dependency on the Linux build host.
    meson = uam / "meson.build"
    text = meson.read_text().replace("from distutils.version import StrictVersion", "")
    text = text.replace('assert StrictVersion(mako.__version__) > StrictVersion("0.8.0")',
                        'assert tuple(map(int, mako.__version__.split(".")[:2])) >= (0, 8)')
    if meson.read_text() != text:
        meson.write_text(text)
    # Use the same source identity as the native build and changes.json.
    identity = run(["bash", "-c", '{ echo "$1"; sha256sum "$2" | sed "s|$3/||"; } | sha256sum | cut -c1-16',
                    "uam-id", UAM_COMMIT, patch, ROOT], capture=True)
    header = uam / "source/o2n_id.h"
    content = '#define O2N_UAM_ID "' + identity + '"\n'
    if not header.is_file() or header.read_text() != content:
        header.write_text(content)
    ub = WORK / "uam"
    configure = ["meson", "setup", ub, uam, "--cross-file", ROOT / "scripts/windows/mingw.ini",
                 "--buildtype=release", "-Dcpp_link_args=" + json.dumps([str(resource)])]
    if (ub / "build.ninja").is_file():
        configure.append("--reconfigure")
    run(configure)
    run(["ninja", "-C", ub, "-j", jobs])

    st = checkout("switch-tools", "https://github.com/switchbrew/switch-tools", SWITCH_TOOLS_COMMIT)
    tools = WORK / "tools"
    tools.mkdir(exist_ok=True)
    for name, sources in (("nacptool", ["nacptool.c"]), ("npdmtool", ["npdmtool.c", "cJSON.c"])):
        run([CROSS + "gcc", "-O2", "-D__USE_MINGW_ANSI_STDIO=1", "-D_WIN32_WINNT=0x0600",
             *[st / "src" / f for f in sources], resource, "-o", tools / (name + ".exe")])

    hbp = checkout("hacBrewPack", "https://github.com/gayhearts/hacBrewPack", HBP_COMMIT)
    archive = download("https://github.com/Mbed-TLS/mbedtls/archive/refs/tags/v2.16.12.tar.gz",
                       CACHE / "mbedtls-2.16.12.tar.gz", MBED_SHA)
    mbed = CACHE / "mbedtls"
    if not (mbed / "CMakeLists.txt").is_file():
        with tarfile.open(archive) as tf:
            tf.extractall(CACHE, filter="data")
        (CACHE / "mbedtls-2.16.12").rename(mbed)
    config = mbed / "include/mbedtls/config.h"
    text = config.read_text()
    text = text.replace("//#define MBEDTLS_CMAC_C", "#define MBEDTLS_CMAC_C")
    text = text.replace("//#define MBEDTLS_CHECK_PARAMS", "#define MBEDTLS_CHECK_PARAMS")
    text = re.sub(r"^//?#define MBEDTLS_PARAM_FAILED\( cond \).*assert.*$",
                  "#define MBEDTLS_PARAM_FAILED( cond ) ((void) 0)", text, flags=re.M)
    config.write_text(text)
    mb = WORK / "mbedtls"
    cmake_build(mbed, mb, jobs, "-DENABLE_PROGRAMS=OFF", "-DENABLE_TESTING=OFF",
                "-DUSE_SHARED_MBEDTLS_LIBRARY=OFF")
    sources = re.search(r"^hacbrewpack: (.+)$", (hbp / "src/Makefile").read_text(), re.M).group(1).split()
    run([CROSS + "gcc", "-O2", "-std=gnu11", "-D__USE_MINGW_ANSI_STDIO=1", "-D_FILE_OFFSET_BITS=64",
         "-I" + str(mbed / "include"), *[hbp / "src" / s.replace(".o", ".c") for s in sources],
         resource,
         "-L" + str(mb / "library"), "-lmbedtls", "-lmbedx509", "-lmbedcrypto", "-lws2_32",
         "-o", tools / "hacbrewpack.exe"])
    shutil.copy2(ub / "uam.exe", tools / "o2n-uam.exe")

    run(["dotnet", "publish", ROOT / "tools/shaders/xlate/o2n_xlate.csproj", "-c", "Release",
         "-r", "win-x64", "--self-contained", "true", "-o", WORK / "xlate",
         "--artifacts-path", WORK / "dotnet-build", "-p:InvariantGlobalization=true",
         "-p:IncludeSourceRevisionInInformationalVersion=false", "-p:UseSharedCompilation=false",
         "-nodeReuse:false"])


def switch_binaries(package):
    """Reuse a verified release only when its Switch build inputs match locally."""
    name = "ounce2nx-toolkit-linux-x86_64.zip"
    archive = download(f"https://github.com/traumzip/Ounce2NX/releases/download/{SWITCH_RELEASE}/{name}",
                       CACHE / name, SWITCH_SHA)
    with zipfile.ZipFile(archive) as z:
        manifest = json.loads(z.read("manifest.json"))
        commit = manifest.get("commit", "")
        if not re.fullmatch("[0-9a-f]{40}", commit):
            raise RuntimeError("Release toolkit has no source commit")
        if subprocess.run(["git", "cat-file", "-e", commit + "^{commit}"], cwd=ROOT).returncode:
            run(["git", "fetch", "origin", commit])
        changed = subprocess.run(["git", "diff", "--quiet", commit, "--", *SWITCH_INPUTS], cwd=ROOT).returncode
        untracked = run(["git", "ls-files", "--others", "--exclude-standard", "--", *SWITCH_INPUTS], capture=True)
        if changed or untracked:
            raise RuntimeError("Switch build inputs differ from the verified release. Build the runtime/settings with devkitPro; do not reuse this release.")
        for entry in z.namelist():
            if entry in ("build/o2n-game.nso", "build/Ounce2NX.nro") or entry.startswith("build/licenses/"):
                # Entry paths of the pinned, hash-verified toolkit; never extract other tools.
                data = z.read(entry)
                if entry.endswith("/"):
                    continue
                if hashlib.sha256(data).hexdigest() != manifest["files"].get(entry):
                    raise RuntimeError("Switch toolkit member SHA-256 mismatch: " + entry)
                dest = package / entry
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(data)
    for name in ("o2n-game.nso", "Ounce2NX.nro"):
        if not (package / "build" / name).is_file():
            raise RuntimeError("Missing Switch binary: " + name)
    return {"release": SWITCH_RELEASE, "commit": commit, "archive_sha256": SWITCH_SHA,
            "verified_build_inputs": SWITCH_INPUTS}


def install_python(package):
    archive = download("https://github.com/astral-sh/python-build-standalone/releases/download/20261026/" +
                       PY_NAME.replace("+", "%2B"), CACHE / PY_NAME, PY_SHA)
    with tarfile.open(archive) as tf:
        tf.extractall(package, filter="data")
    python = package / "python"
    for path in python.rglob("*.pdb"):
        path.unlink()
    # Keep Python's supplied licences, omit unused Tcl/Tk, IDLE and dbm.
    for pattern in ("tcl", "Lib/tkinter", "Lib/idlelib", "Lib/turtledemo", "Lib/dbm", "Lib/site-packages/pip"):
        shutil.rmtree(python / pattern, ignore_errors=True)
    for path in (python / "Lib/site-packages").glob("pip-*.dist-info"):
        shutil.rmtree(path)
    for pattern in ("DLLs/_tkinter*", "DLLs/tcl*", "DLLs/tk*", "DLLs/_dbm*", "Scripts/pip*.exe"):
        for path in python.glob(pattern):
            path.unlink()
    site = python / "Lib/site-packages"
    site.mkdir(parents=True, exist_ok=True)
    # Get the exact Windows wheels via PyPI metadata; verify PyPI's SHA-256.
    # No Linux pip or Windows interpreter is required to unpack a wheel.
    wheels = []
    for name, version in (("lz4", "4.4.5"), ("backports.zstd", "1.8.1")):
        metadata = json.loads(run(["curl", "-fsSL", "--retry", "3", f"https://pypi.org/pypi/{name}/{version}/json"], capture=True))
        assets = [f for f in metadata["urls"] if f["filename"].endswith("cp312-cp312-win_amd64.whl")]
        if len(assets) != 1:
            raise RuntimeError("No unique Python 3.12 Windows x64 wheel for " + name)
        asset = assets[0]
        wheel = download(asset["url"], CACHE / asset["filename"], asset["digests"]["sha256"])
        with zipfile.ZipFile(wheel) as z:
            z.extractall(site)
        wheels.append({"filename": wheel.name, "sha256": asset["digests"]["sha256"]})
    return wheels


def licences(package):
    """Use the project's licence inventory, with cross-build source locations."""
    spec = importlib.util.spec_from_file_location("collect_licenses", ROOT / "scripts/collect-licenses.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    out = package / "resources/licenses"
    # CMake already assembled GUI licences; preserve their index.
    index = (out / "README.txt").read_text()
    replacements = {"external/hacBrewPack-src/": "external/windows/hacBrewPack/",
                    "external/mbedtls-src/": "external/windows/mbedtls/",
                    "external/uam-src/": "external/windows/uam/"}
    for name, version, licence, url, builds, texts, note in module.PARTS:
        if "tools" not in builds or "gui" in builds:
            continue
        index += f"\n{name}\n  {version}, {licence}\n  {url}\n"
        for dest, source in texts.items():
            if source.startswith("external/xlate/licenses/"):
                # NuGet's runtime pack provides the exact Windows runtime notices.
                continue
            for old, new in replacements.items():
                source = source.replace(old, new)
            target = out / dest
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / source, target)
    sdl = ROOT / "external/borealis/library/lib/extern/SDL"
    for name, source in {"SDL2.txt": sdl / "LICENSE.txt", "SDL2-hidapi.txt": sdl / "src/hidapi/LICENSE.txt",
                         "SDL2-hidapi-bsd.txt": sdl / "src/hidapi/LICENSE-bsd.txt",
                         "SDL2-libm.txt": ROOT / "third_party/licenses/SDL2-libm.txt",
                         "SDL2-qsort.txt": ROOT / "third_party/licenses/SDL2-qsort.txt",
                         "SDL2-yuv2rgb.txt": sdl / "src/video/yuv2rgb/LICENSE"}.items():
        shutil.copyfile(source, out / name)
    index += "\nSDL2 (including HIDAPI, fdlibm, qsort, yuv2rgb): SDL2*.txt.\n"
    # Runtime-pack licence files are under NuGet's package directory, not
    # the Linux dotnet installation (whose notices describe another build).
    nuget = Path(os.environ.get("NUGET_PACKAGES", Path.home() / ".nuget/packages"))
    runtime = json.loads((WORK / "xlate/o2n_xlate.runtimeconfig.json").read_text())
    version = next(f["version"] for f in runtime["runtimeOptions"]["includedFrameworks"]
                   if f["name"] == "Microsoft.NETCore.App")
    pack = nuget / "microsoft.netcore.app.runtime.win-x64" / version
    if not pack.is_dir():
        raise RuntimeError("No Windows .NET runtime pack licence texts for " + version)
    for name in ("LICENSE.TXT", "THIRD-PARTY-NOTICES.TXT"):
        matches = list(pack.rglob(name))
        if not matches:
            raise RuntimeError("Missing .NET runtime licence " + name)
        shutil.copyfile(matches[0], out / ("dotnet-" + name))
    index += "\nWindows .NET runtime: dotnet-LICENSE.TXT, dotnet-THIRD-PARTY-NOTICES.TXT.\n"
    index += "\nWindows Python and its libraries: python/LICENSE*.txt in this package.\n"
    shutil.copytree(ROOT / "third_party/licenses/python", out / "python", dirs_exist_ok=True)
    index += "Python dependency notices: resources/licenses/python/ (python-build-standalone 20261026).\n"
    index += "Python wheel notices: python/Lib/site-packages/*.dist-info/licenses.\n"
    index += "Switch runtime and settings licences: build/licenses/README.txt.\n"
    index += "MinGW-w64 runtime notices: mingw-runtime/; GCC Runtime Library Exception applies to libgcc/libstdc++.\n"
    notices = out / "mingw-runtime"
    notices.mkdir(exist_ok=True)
    # Arch packages ship their licensing materials separately from the DLLs.
    candidates = [Path("/usr/share/licenses/mingw-w64-crt"), Path("/usr/share/licenses/mingw-w64-headers"),
                  Path("/usr/share/licenses/mingw-w64-winpthreads"), Path("/usr/share/licenses/mingw-w64-gcc"), Path("/usr/share/licenses/libgcc"),
                  Path("/usr/share/licenses/libstdc++")]
    gpl = next((p for p in (Path("/usr/share/licenses/spdx/GPL-3.0-only.txt"),
                            Path("/usr/share/licenses/common/GPL3")) if p.is_file()), None)
    if gpl is None:
        raise RuntimeError("GCC licence text missing (pacman: licenses)")
    shutil.copyfile(gpl, notices / "GPL-3.0.txt")
    for source in candidates:
        if source.is_dir():
            shutil.copytree(source, notices / source.name, dirs_exist_ok=True)
    if not any(notices.iterdir()):
        raise RuntimeError("MinGW runtime licence texts not found in /usr/share/licenses")
    (out / "README.txt").write_text(index)
    # Source corresponding to the packaged GPL-2.0 hacBrewPack, including our build recipe.
    source_zip = package / "hacbrewpack-source.zip"
    run(["git", "archive", "--format=zip", "--prefix=hacBrewPack/", "-o", source_zip,
         HBP_COMMIT, "--", ".", ":(exclude)src/mbedtls"], cwd=CACHE / "hacBrewPack")
    with zipfile.ZipFile(source_zip, "a", zipfile.ZIP_DEFLATED) as z:
        z.write(CACHE / "mbedtls-2.16.12.tar.gz", "mbedtls-2.16.12.tar.gz")
        for name in ("scripts/build-windows.py", "scripts/windows/mingw.cmake", "scripts/windows/utf8.manifest"):
            z.write(ROOT / name, name)


def install_software_renderer(package):
    if not shutil.which("7z"):
        raise RuntimeError("The software-renderer build needs 7z (pacman: 7zip)")
    archive = download("https://github.com/pal1000/mesa-dist-win/releases/download/26.3.1/" + MESA_FILE,
                       CACHE / MESA_FILE, MESA_SHA)
    dest = package / "renderers/software"
    dest.mkdir(parents=True, exist_ok=True)
    run(["7z", "e", "-y", archive, "-o" + str(dest), "x64/opengl32.dll", "x64/libgallium_wgl.dll"])
    for filename, url, digest in (
            ("LICENSE.Mesa.txt", "https://gitlab.freedesktop.org/mesa/mesa/-/raw/mesa-26.3.1/docs/license.rst",
             "0d1a0472ecc81830e75c20d59b0ea02841e3db21255e0ebad97ab682c54d6615"),
            ("LICENSE.LLVM.txt", "https://raw.githubusercontent.com/llvm/llvm-project/llvmorg-23.1.6/llvm/LICENSE.TXT",
             "8d85c1057d742e597985c7d4e6320b015a9139385cff4cbae06ffc0ebe89afee")):
        source = download(url, CACHE / filename, digest)
        shutil.copyfile(source, dest / filename)
    (dest / "README.txt").write_text(
        "Mesa 26.3.1, with LLVM 23.1.6, Windows x64 MSVC distribution.\n"
        "Source and build instructions: https://github.com/pal1000/mesa-dist-win/tree/26.3.1\n"
        "Archive: " + MESA_FILE + "\nSHA-256: " + MESA_SHA + "\n"
        "Only the desktop OpenGL driver and its Gallium library are included.\n"
        "Ounce2NX selects llvmpipe for software rendering when system OpenGL is unavailable.\n")
    return {"mesa": "26.3.1", "llvm": "23.1.6", "archive": MESA_FILE, "sha256": MESA_SHA,
            "files": {p.name: sha256(p) for p in dest.glob("*.dll")}}


def package_app(software_renderer=False):
    staging = WORK / "package.tmp"
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir()
    source_hashes = copy_snapshot(ROOT, staging)
    gui = WORK / "gui"
    shutil.copy2(gui / "ounce2nx-gui.exe", staging / "Ounce2NX.exe")
    for name in ("resources", "engine"):
        shutil.copytree(gui / name, staging / name, dirs_exist_ok=True)
    shutil.copytree(WORK / "tools", staging / "external/bin")
    shutil.copytree(WORK / "xlate", staging / "external/xlate",
                    ignore=shutil.ignore_patterns("*.pdb"))
    switch = switch_binaries(staging)
    wheels = install_python(staging)
    renderer = install_software_renderer(staging) if software_renderer else None
    shutil.copyfile(ROOT / "scripts/windows/Diagnose.cmd", staging / "Diagnose.cmd")
    runtime_dirs = [Path("/usr/x86_64-w64-mingw32/bin")]
    for name in ("libstdc++-6.dll", "libgcc_s_seh-1.dll", "libwinpthread-1.dll"):
        path = Path(run([CROSS + "g++", "-print-file-name=" + name], capture=True))
        if path.is_file():
            runtime_dirs.append(path.resolve().parent)
    runtime_dirs += [staging / "python", staging / "python/DLLs", staging / "external/xlate"]
    # Dependencies may live beside another executable, e.g. Python's VC runtime.
    folders = {f.parent for f in staging.rglob("*") if f.suffix.lower() in (".exe", ".dll", ".pyd")}
    for folder in sorted(folders):
        bundle_dlls(folder, runtime_dirs)
    licences(staging)
    manifest = {"target": "windows-x86_64", "local_build": True,
                "commit": run(["git", "rev-parse", "HEAD"], capture=True),
                "source_sha256": source_hashes, "switch_binaries": switch,
                "python": {"archive": PY_NAME, "sha256": PY_SHA, "wheels": wheels},
                "software_renderer": renderer,
                "native_sources": {"uam": UAM_COMMIT, "hacBrewPack": HBP_COMMIT,
                                   "mbedtls": "2.16.12", "switch-tools": SWITCH_TOOLS_COMMIT}}
    (staging / "windows-build.json").write_text(json.dumps(manifest, indent=2) + "\n")
    (staging / "WINDOWS.txt").write_text("Local Windows x64 build (Windows 10 version 1903 or later). Start Ounce2NX.exe.\n"
        "Python, .NET and conversion tools are included. Keep this folder together.\n"
        "Movie conversion requires ffmpeg on PATH. FTP and SD card copying need no extra tools.\n"
        "If the window closes at startup, run Diagnose.cmd to save ounce2nx-startup.log.\n"
        "This contains local source changes; see windows-build.json for their hashes.\n"
        "Do not distribute your keys or game dumps with this package.\n")
    if PACKAGE.exists():
        shutil.rmtree(PACKAGE)
    staging.rename(PACKAGE)
    archive = PACKAGE.with_suffix(".zip")
    part = archive.with_suffix(".zip.part")
    with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for path in sorted(PACKAGE.rglob("*")):
            if path.is_file():
                z.write(path, PACKAGE.name + "/" + path.relative_to(PACKAGE).as_posix())
    os.replace(part, archive)
    archive.with_suffix(".zip.sha256").write_text(sha256(archive) + "  " + archive.name + "\n")
    print("\nWindows build: " + str(archive), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="only check Linux build dependencies")
    parser.add_argument("--jobs", type=int, default=min(os.cpu_count() or 2, 8))
    parser.add_argument("--software-renderer", action="store_true",
                        help="include Mesa/LLVMpipe for Windows VMs without OpenGL 3.2")
    args = parser.parse_args()
    if args.jobs < 1:
        parser.error("--jobs must be positive")
    prerequisites()
    if args.check:
        print("Windows build prerequisites: OK")
        return
    WORK.mkdir(parents=True, exist_ok=True)
    CACHE.mkdir(parents=True, exist_ok=True)
    build_native(str(args.jobs))
    package_app(args.software_renderer)


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, subprocess.CalledProcessError) as error:
        sys.exit("build-windows: " + str(error))
