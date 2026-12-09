# Building

## Prerequisites

- Linux x86-64.
- [devkitPro](https://devkitpro.org/) at `/opt/devkitpro` with devkitA64,
  libnx, deko3d, uam and switch-tools.
- `make`, `git`, `patch`, `curl`, `sha256sum`, `python3` (with `venv`), a C
  and C++ compiler, `cmake` and `ninja`.
- For the shader tools: `meson`, `bison`, `flex`, Python's `mako` module and
  the .NET 10 SDK.
- For the desktop app: a C++17 compiler and SDL2 with its development files.
- For `make game`: your own console's keyset.

## First setup

```bash
./scripts/bootstrap.sh
source scripts/env.sh
```

`bootstrap.sh` checks the toolchain, writes `.env` from `.env.example`,
builds hacBrewPack and fetches borealis into `external/`, and builds the
runtime and the settings app. Install the shader tools' prerequisites
first: the runtime's upscalers are compiled with Ounce2NX's uam, and
without it they stay off. Then edit `.env`:

| Variable | Meaning |
|---|---|
| `O2N_KEYS` | your keyset (default `~/.switch/prod.keys`) |
| `O2N_VIA` | how `sdftp.py` reaches the SD card: `ftp` (default), `usb` or a card folder |
| `O2N_FTP_HOST`, `O2N_FTP_PORT`, `O2N_FTP_USER`, `O2N_FTP_PASS` | the console's FTP server |
| `O2N_OUTPUT` | a folder for titles and shader packs, outside the checkout |

## Build targets

| Command | Result |
|---|---|
| `make` | `build/o2n-game.nso` (the runtime) and `build/Ounce2NX.nro` (the settings app). The runtime's log names it by its build ID, so titles need building again only when its code changed |
| `make shader-tools` | uam with Ounce2NX's patch, the shader translator and the extractor's Python, under `external/` |
| `make gui` | the desktop app, `build/gui/ounce2nx-gui` |
| `make game PROFILE=games/<folder>` | one game's title, `build/games/<Name>.nsp` |
| `make check-cave` | checks that a profile's cave code (`games/*/asm`) matches its patch files |
| `make check-public` | checks the tree for keys, game files and local paths |
| `make clean` | removes build output |

Downloads, all into `external/`: borealis and hacBrewPack at fixed commits,
Mbed TLS 2.16.12, portable-file-dialogs and the IBM Plex fonts (checked
against their hashes), the uam source, the translator's NuGet packages, and
the Python packages in `tools/shaders/requirements.txt`. No game data, keys
or firmware.

## Release builds

```bash
make
O2N_XLATE_SELF_CONTAINED=1 make shader-tools
python3 scripts/build-toolkit.py --out dist
scripts/build-appimage.sh
scripts/test-appimage.sh dist/Ounce2NX-x86_64.AppImage
```

`build-toolkit.py` packs the prebuilt tools, `build-appimage.sh` the
AppImage, and `test-appimage.sh` checks it with no tools on the PATH.
`build-appimage.sh` also needs `mksquashfs` and the development files SDL2
needs for X11, Wayland and OpenGL (its header lists them).

A release must be built on a system as old as Ubuntu 22.04: newer glibc
versions are refused. The release workflow does this on GitHub Actions
([gui.md](gui.md#prebuilt-tools)). For a local test on a newer system, add
`--allow-libs` to `build-toolkit.py` and `build-appimage.sh`.

Release builds need a git checkout (a clone, not a downloaded archive):
the toolkit and the AppImage are made for the commit checked out. Without
a GitHub `origin` remote, set `O2N_APPIMAGE_REPO=<owner>/<repo>` first: the
AppImage records it as the repository its source comes from.

## Local Windows x64 build from Linux

The local cross-build uses MinGW-w64. On Arch Linux or Garuda, install its
build prerequisites:

```bash
sudo pacman -Syu --needed mingw-w64-gcc cmake ninja meson dotnet-sdk python-mako bison flex git make curl
```

Then, from this checkout:

```bash
./scripts/build-windows.sh --check
./scripts/build-windows.sh --jobs 8
```

The result is `build/windows/Ounce2NX-windows-x86_64.zip`. Extract the whole
archive on Windows 10 version 1903 or later (including Windows 11) and start
`Ounce2NX.exe`. The native executables request the UTF-8 Windows code page
so that non-ASCII paths also work in their C filesystem calls. Python, the extractor's
packages, the .NET runtime and the native conversion tools are included.
Movie conversion still requires ffmpeg on PATH.

This command snapshots the current local source, including uncommitted
changes, and records the source hashes in `windows-build.json`. Downloaded
sources are cached in `external/windows/`; Windows objects and binaries
stay under `build/windows/`, separately from Linux builds. It does not
install system packages or change GitHub Actions.

The Switch runtime and settings application are reused from the pinned
release after checking the archive checksum, member hashes and matching
Switch build inputs. If those inputs have changed, the command refuses to
reuse the release binaries; a matching devkitPro build is then needed.

For WinBoat, Remote Desktop, or Windows without an OpenGL 3.2 driver, add
`--software-renderer` to the build command. This downloads a pinned Mesa
Windows distribution and bundles its LLVMpipe renderer (needs `7z`, from
Arch's `7zip` package). The app checks the actual OpenGL version before
starting and automatically uses the bundled software renderer when needed.
The renderer only draws the desktop interface; the conversion tools are
unchanged. Set `O2N_SOFTWARE_RENDERING=1` to force it for diagnostics.
`Diagnose.cmd` saves startup output and the process exit code in
`ounce2nx-startup.log` next to the executable.

For a local smoke test with Wine:

```bash
sudo pacman -S --needed wine  # if Wine is missing
./scripts/test-windows.sh
# Also open the GUI, capture a screenshot and exit (requires a display):
O2N_TEST_GUI=1 ./scripts/test-windows.sh
# Exercise automatic software fallback (build with --software-renderer first):
O2N_TEST_GUI=1 O2N_TEST_SOFTWARE=1 ./scripts/test-windows.sh
```

Tests use `build/windows/wine-prefix/` and a relocated copy of the package
whose path contains spaces and an accent. They exercise Python imports,
the translator, shader compilation, NACP/NPDM generation and engine
diagnostics without an external Windows Python or .NET installation.
They also construct a non-installable NSP using synthetic test keys and
Ounce2NX's own runtime, exercising file access in Unicode directories.
Wine checks do not replace testing on Windows or with a real console.

## Troubleshooting

| Problem | Fix |
|---|---|
| `Please set DEVKITPRO` | `source scripts/env.sh` |
| deko3d or uam not found | install the devkitPro packages `deko3d` and `uam` |
| `make game` says keys are missing | set `O2N_KEYS` to your keyset |
| `hacbrewpack not found` | run `scripts/build-hacbrewpack.sh` |
| The install stays at "checking" | the console lacks signature patches |
| "No game files for this title" | copy the game (`sdftp.py push-game`) |
