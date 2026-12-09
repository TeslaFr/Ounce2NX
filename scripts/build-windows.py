#!/usr/bin/env python3
"""Build a portable Windows x64 Ounce2NX on Linux. No system installations.

Usage: scripts/build-windows.sh [--check] [--jobs N] [--software-renderer]
       [--switch-dir DIR] [--out DIR] [--release]
Outputs: desktop ZIP, toolkit ZIP, corresponding sources and SHA256SUMS in dist/.
The desktop uses the same bundled-source/toolkit/Python format as the AppImage.
--release requires a clean checkout and uses exactly the checked-out commit.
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
import tempfile
import time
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
        if name == ".git" or name.startswith((".git/", "build/", "dist/", "external/", "private/", "docs/superpowers/")):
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


def switch_binaries(package, artifact=None, commit=None):
    """Current workflow's Switch build, or a source-verified local fallback."""
    if artifact is not None:
        artifact = Path(artifact).resolve()
        manifest = json.loads((artifact / "switch-manifest.json").read_text())
        if manifest.get("commit") != commit:
            raise RuntimeError("Switch artifact commit does not match the checkout commit")
        files = manifest.get("files") or {}
        for name in ("build/o2n-game.nso", "build/Ounce2NX.nro"):
            if name not in files:
                raise RuntimeError("Switch artifact is missing " + name)
        checked = []
        for name, digest in files.items():
            src = artifact / name
            if not (name in ("build/o2n-game.nso", "build/Ounce2NX.nro") or name.startswith("build/licenses/")):
                raise RuntimeError("Unexpected Switch artifact path: " + name)
            if not src.resolve().is_relative_to(artifact) or not src.is_file() or sha256(src) != digest:
                raise RuntimeError("Switch artifact member SHA-256 mismatch: " + name)
            checked.append((name, src))
        for name, src in checked:
            dest = package / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dest)
        return {"commit": commit, "files": files, "origin": "workflow"}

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


def licences(package, tools):
    """GUI/Python/SDL notices beside the app; runtime/tool notices in toolkit."""
    spec = importlib.util.spec_from_file_location("collect_licenses", ROOT / "scripts/collect-licenses.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.check_extracts()
    out = package / "resources/licenses"
    index = (out / "README.txt").read_text()
    tool_out = tools / "build/licenses"
    shutil.rmtree(tool_out, ignore_errors=True)
    tool_out.mkdir(parents=True)
    tool_index = ["Licences of the Switch runtime, settings app and Windows host tools.\n"]
    replacements = {"external/hacBrewPack-src/": "external/windows/hacBrewPack/",
                    "external/mbedtls-src/": "external/windows/mbedtls/",
                    "external/uam-src/": "external/windows/uam/"}
    nuget = Path(os.environ.get("NUGET_PACKAGES", Path.home() / ".nuget/packages"))
    runtime = json.loads((WORK / "xlate/o2n_xlate.runtimeconfig.json").read_text())
    version = next(f["version"] for f in runtime["runtimeOptions"]["includedFrameworks"]
                   if f["name"] == "Microsoft.NETCore.App")
    pack = nuget / "microsoft.netcore.app.runtime.win-x64" / version
    dotnet = {"dotnet.txt": pack / "LICENSE.TXT",
              "dotnet-ThirdPartyNotices.txt": pack / "THIRD-PARTY-NOTICES.TXT"}
    for name, ver, licence, url, builds, texts, note in module.PARTS:
        if not set(builds) & {"settings", "runtime", "tools"}:
            continue
        tool_index.append(f"{name}\n  {ver}, {licence}\n  {url}\n  " + ", ".join(texts) + "\n")
        for dest, source in texts.items():
            for old, new in replacements.items():
                source = source.replace(old, new)
            src = dotnet.get(dest, ROOT / source)
            target = tool_out / dest
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, target)
    sdl = ROOT / "external/borealis/library/lib/extern/SDL"
    for name, source in {"SDL2.txt": sdl / "LICENSE.txt", "SDL2-hidapi.txt": sdl / "src/hidapi/LICENSE.txt",
                         "SDL2-hidapi-bsd.txt": sdl / "src/hidapi/LICENSE-bsd.txt",
                         "SDL2-libm.txt": ROOT / "third_party/licenses/SDL2-libm.txt",
                         "SDL2-qsort.txt": ROOT / "third_party/licenses/SDL2-qsort.txt",
                         "SDL2-yuv2rgb.txt": sdl / "src/video/yuv2rgb/LICENSE"}.items():
        shutil.copyfile(source, out / name)
    index += "\nSDL2 (including HIDAPI, fdlibm, qsort, yuv2rgb): SDL2*.txt.\n"
    shutil.copytree(ROOT / "third_party/licenses/python", out / "python", dirs_exist_ok=True)
    index += "Python notices: resources/licenses/python/ and share/ounce2nx/payload/python/LICENSE.txt.\n"
    index += "Python wheels: share/ounce2nx/payload/python/Lib/site-packages/*.dist-info/licenses.\n"
    index += "Runtime and tool notices: build/licenses/ in the payload's toolkit ZIP.\n"
    # Arch and Ubuntu install these notices in different locations.
    candidates = [Path("/usr/share/licenses") / n for n in
                  ("mingw-w64-crt", "mingw-w64-headers", "mingw-w64-winpthreads", "mingw-w64-gcc", "libgcc", "libstdc++")]
    candidates += [Path("/usr/share/doc") / n for n in
                   ("mingw-w64-common", "mingw-w64-x86-64-dev", "gcc-mingw-w64-base",
                    "gcc-mingw-w64-x86-64-posix", "g++-mingw-w64-x86-64-posix")]
    notices = out / "mingw-runtime"
    notices.mkdir(exist_ok=True)
    for source in candidates:
        if source.is_dir():
            shutil.copytree(source, notices / source.name, dirs_exist_ok=True,
                            ignore=shutil.ignore_patterns("changelog*", "README*", "NEWS*"))
    gpl = next((p for p in (Path("/usr/share/licenses/spdx/GPL-3.0-only.txt"),
                            Path("/usr/share/licenses/common/GPL3"),
                            Path("/usr/share/common-licenses/GPL-3")) if p.is_file()), None)
    if gpl is None or not any(notices.iterdir()):
        raise RuntimeError("MinGW/GCC licence texts are missing")
    shutil.copyfile(gpl, notices / "GPL-3.0.txt")
    shutil.copytree(notices, tool_out / "mingw-runtime", dirs_exist_ok=True)
    tool_index.append("MinGW/GCC runtime: mingw-runtime/ (GCC Runtime Library Exception).\n")
    index += "MinGW/GCC runtime: mingw-runtime/ (GCC Runtime Library Exception).\n"
    (out / "README.txt").write_text(index)
    (tool_out / "README.txt").write_text("\n".join(tool_index))


def hacbrewpack_source(out):
    name = "hacbrewpack-source-" + HBP_COMMIT[:12] + "-windows.zip"
    path = out / name
    run(["git", "archive", "--format=zip", "--prefix=hacBrewPack/", "-o", path,
         HBP_COMMIT, "--", ".", ":(exclude)src/mbedtls"], cwd=CACHE / "hacBrewPack")
    with zipfile.ZipFile(path, "a", zipfile.ZIP_DEFLATED) as z:
        z.write(CACHE / "mbedtls-2.16.12.tar.gz", "mbedtls-2.16.12.tar.gz")
        for item in ("scripts/build-windows.py", "scripts/windows/mingw.cmake", "scripts/windows/utf8.manifest"):
            z.write(ROOT / item, item)
        z.writestr("README.txt", "hacBrewPack " + HBP_COMMIT + " with Mbed TLS 2.16.12.\n"
                   "Windows cross-build recipe: build_native() in scripts/build-windows.py.\n"
                   "The repository source, required by that script, accompanies the desktop app in source.zip.\n")
    return path, {"url": "https://github.com/gayhearts/hacBrewPack", "commit": HBP_COMMIT,
                  "license": "GPL-2.0", "source": name, "mbedtls": "2.16.12"}


def write_source(root, path, repository, release=False):
    root = Path(root)
    base = run(["git", "rev-parse", "HEAD"], cwd=root, capture=True)
    dirty = bool(run(["git", "status", "--porcelain"], cwd=root, capture=True))
    if release and dirty:
        raise RuntimeError("Release builds require a clean committed checkout")
    repo = repository.split("/")[1]
    if not dirty:
        run(["git", "archive", "--format=zip", "--prefix=" + repo + "-" + base + "/",
             "-o", Path(path).resolve(), base], cwd=root)
        return base, base
    # A local tree gets a content identity, so another dirty build cannot
    # reuse a previously installed checkout with different source contents.
    with tempfile.TemporaryDirectory() as tmp:
        tree = Path(tmp)
        hashes = copy_snapshot(root, tree)
        commit = hashlib.sha1(json.dumps(hashes, sort_keys=True).encode()).hexdigest()
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            z.comment = commit.encode("ascii")
            for name in sorted(hashes):
                z.write(tree / name, repo + "-" + commit + "/" + name)
    return commit, base


def write_toolkit(tree, path, commit, hbp):
    files = sorted(p for prefix in ("build", "external") for p in (tree / prefix).rglob("*") if p.is_file())
    manifest = {"commit": commit, "os": "windows", "arch": "x86_64",
                "built": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "files": {p.relative_to(tree).as_posix(): sha256(p) for p in files},
                "sources": {"hacbrewpack": hbp}}
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("manifest.json", json.dumps(manifest, indent=1))
        for p in files:
            z.write(p, p.relative_to(tree).as_posix())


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


def write_checksums(out, files):
    sums = out / "SHA256SUMS"
    entries = {}
    if sums.is_file():
        for line in sums.read_text().splitlines():
            fields = line.split()
            if len(fields) == 2: entries[fields[1]] = fields[0]
    for path in files: entries[path.name] = sha256(path)
    sums.write_text("".join(entries[name] + "  " + name + "\n" for name in sorted(entries)))


def package_app(software_renderer=False, switch_dir=None, out=None, release=False):
    out = Path(out or ROOT / "dist").resolve()
    out.mkdir(parents=True, exist_ok=True)
    base = run(["git", "rev-parse", "HEAD"], capture=True)
    remote = os.environ.get("GITHUB_REPOSITORY") or run(["git", "remote", "get-url", "origin"], capture=True)
    repository = re.sub(r"^.*github\.com[:/]", "", remote).removesuffix(".git")
    if not re.fullmatch(r"[A-Za-z0-9._-]+/[A-Za-z0-9._-]+", repository):
        raise RuntimeError("No GitHub owner/repository for the bundled source")
    staging, tools = WORK / "package.tmp", WORK / "toolkit.tmp"
    for folder in (staging, tools):
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir()
    payload = staging / "share/ounce2nx/payload"
    payload.mkdir(parents=True)
    commit, base = write_source(ROOT, payload / "source.zip", repository, release)
    gui = WORK / "gui"
    shutil.copy2(gui / "ounce2nx-gui.exe", staging / "Ounce2NX.exe")
    for name in ("resources", "engine"):
        shutil.copytree(gui / name, staging / name, dirs_exist_ok=True)
    shutil.copytree(WORK / "tools", tools / "external/bin")
    shutil.copytree(WORK / "xlate", tools / "external/xlate", ignore=shutil.ignore_patterns("*.pdb"))
    switch = switch_binaries(tools, artifact=switch_dir, commit=base)
    wheels = install_python(payload)
    renderer = install_software_renderer(staging) if software_renderer else None
    shutil.copyfile(ROOT / "scripts/windows/Diagnose.cmd", staging / "Diagnose.cmd")
    shutil.copyfile(ROOT / "scripts/windows/diagnose.py", staging / "engine/diagnose.py")
    runtime_dirs = [Path("/usr/x86_64-w64-mingw32/bin")]
    for name in ("libstdc++-6.dll", "libgcc_s_seh-1.dll", "libwinpthread-1.dll"):
        path = Path(run([CROSS + "g++", "-print-file-name=" + name], capture=True))
        if path.is_file(): runtime_dirs.append(path.resolve().parent)
    runtime_dirs += [payload / "python", payload / "python/DLLs", tools / "external/xlate"]
    for folder in sorted({p.parent for tree in (staging, tools) for p in tree.rglob("*")
                          if p.suffix.lower() in (".exe", ".dll", ".pyd")}):
        bundle_dlls(folder, runtime_dirs)
    licences(staging, tools)
    hbp, hbp_info = hacbrewpack_source(out)
    toolkit = out / "ounce2nx-toolkit-windows-x86_64.zip"
    write_toolkit(tools, toolkit, commit, hbp_info)
    shutil.copyfile(toolkit, payload / toolkit.name)
    shutil.copyfile(hbp, payload / hbp.name)
    owner, repo = repository.split("/")
    ref = os.environ.get("GITHUB_REF_NAME") or run(["git", "branch", "--show-current"], capture=True) or base
    if commit != base: ref = "local-" + commit
    doc = {"owner": owner, "repo": repo, "ref": ref, "commit": commit,
           "python": PY_NAME.removesuffix(".tar.gz"), "source": "source.zip",
           "source_sha256": sha256(payload / "source.zip"),
           "toolkit": toolkit.name, "toolkit_sha256": sha256(toolkit),
           "hacbrewpack_source": hbp.name, "hacbrewpack_source_sha256": sha256(hbp)}
    (payload / "payload.json").write_text(json.dumps(doc, indent=1) + "\n")
    metadata = {"target": "windows-x86_64", "commit": commit, "base_commit": base,
                "local_build": commit != base, "switch_binaries": switch,
                "python": {"archive": PY_NAME, "sha256": PY_SHA, "wheels": wheels},
                "software_renderer": renderer,
                "native_sources": {"uam": UAM_COMMIT, "hacBrewPack": HBP_COMMIT,
                                   "mbedtls": "2.16.12", "switch-tools": SWITCH_TOOLS_COMMIT}}
    (staging / "windows-build.json").write_text(json.dumps(metadata, indent=2) + "\n")
    (staging / "WINDOWS.txt").write_text(
        "Windows x64, Windows 10 version 1903 or later. Start Ounce2NX.exe.\n"
        "Keep this folder together. Python, .NET and conversion tools are included.\n"
        "At first start, the app installs its own version below %LOCALAPPDATA%/Ounce2NX.\n"
        "Sources and tools are bundled in share/ounce2nx/payload, as in the Linux AppImage.\n"
        "Movie conversion requires ffmpeg on PATH.\n"
        "For startup errors, run Diagnose.cmd to save ounce2nx-startup.log.\n")
    if PACKAGE.exists(): shutil.rmtree(PACKAGE)
    staging.rename(PACKAGE)
    archive = out / (PACKAGE.name + ".zip")
    part = archive.with_suffix(".zip.part")
    with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for path in sorted(PACKAGE.rglob("*")):
            if path.is_file(): z.write(path, PACKAGE.name + "/" + path.relative_to(PACKAGE).as_posix())
    os.replace(part, archive)
    write_checksums(out, (toolkit, hbp, archive))
    print("\nWindows build: " + str(archive), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="only check Linux build dependencies")
    parser.add_argument("--jobs", type=int, default=min(os.cpu_count() or 2, 8))
    parser.add_argument("--software-renderer", action="store_true",
                        help="include Mesa/LLVMpipe for Windows VMs without OpenGL 3.2")
    parser.add_argument("--switch-dir", type=Path, help="Switch artifact from this workflow run")
    parser.add_argument("--out", type=Path, default=ROOT / "dist")
    parser.add_argument("--release", action="store_true", help="require clean committed source")
    args = parser.parse_args()
    if args.jobs < 1:
        parser.error("--jobs must be positive")
    prerequisites()
    if args.check:
        print("Windows build prerequisites: OK")
        return
    WORK.mkdir(parents=True, exist_ok=True)
    CACHE.mkdir(parents=True, exist_ok=True)
    if args.release and run(["git", "status", "--porcelain"], capture=True):
        raise RuntimeError("Release builds require a clean committed checkout")
    build_native(str(args.jobs))
    package_app(args.software_renderer, args.switch_dir, args.out, args.release)


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, subprocess.CalledProcessError) as error:
        sys.exit("build-windows: " + str(error))
