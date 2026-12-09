"""Behavioral checks for the local Windows builder (stdlib unittest)."""
import hashlib
import importlib.util
import json
import zipfile
import os
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

SPEC = importlib.util.spec_from_file_location("windows_build", Path(__file__).parents[1] / "build-windows.py")
build = importlib.util.module_from_spec(SPEC)
if SPEC.loader and Path(SPEC.origin).exists():
    SPEC.loader.exec_module(build)


class BuildTests(unittest.TestCase):
    def test_snapshot_contains_local_edits_and_new_code_without_local_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, dest = Path(tmp) / "repo", Path(tmp) / "package"
            root.mkdir()
            subprocess.run(["git", "init", "-q", root], check=True)
            (root / "src").mkdir()
            (root / "src/main.cpp").write_text("old")
            (root / ".gitignore").write_text("build/\nexternal/\n*.keys\n")
            subprocess.run(["git", "-C", root, "add", "."], check=True)
            (root / "src/main.cpp").write_text("local edit")
            (root / "src/new.cpp").write_text("new source")
            (root / "prod.keys").write_text("private")
            (root / "build").mkdir()
            (root / "build/local.txt").write_text("generated")
            hashes = build.copy_snapshot(root, dest)
            self.assertEqual((dest / "src/main.cpp").read_text(), "local edit")
            self.assertEqual((dest / "src/new.cpp").read_text(), "new source")
            self.assertFalse((dest / "prod.keys").exists())
            self.assertFalse((dest / "build").exists())
            self.assertEqual(hashes["src/main.cpp"], hashlib.sha256(b"local edit").hexdigest())

    def test_download_rejects_corruption_and_does_not_publish_cached_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, dest = Path(tmp) / "source", Path(tmp) / "cache"
            source.write_bytes(b"corrupt")
            with self.assertRaisesRegex(RuntimeError, "SHA-256"):
                build.download(source.as_uri(), dest, "0" * 64)
            self.assertFalse(dest.exists())
            self.assertFalse(dest.with_suffix(".part").exists())

    def test_shader_builder_finds_target_executable_without_override(self):
        spec = importlib.util.spec_from_file_location("shbuild", Path(__file__).parents[2] / "tools/shaders/o2n_shbuild.py")
        shader = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(shader)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "external/bin").mkdir(parents=True)
            (root / "external/xlate").mkdir()
            (root / "external/bin/o2n-uam.exe").touch()
            (root / "external/bin/o2n-uam").touch()
            (root / "external/xlate/o2n_xlate.dll").touch()
            for target, filename in (("nt", "o2n-uam.exe"), ("posix", "o2n-uam")):
                with patch.object(shader, "ROOT", tmp), patch.object(shader.os, "name", target):
                    opts = shader.Opts(["--no-profile", "extract", "work"])
                    self.assertEqual(os.path.basename(opts.uam), filename)

    def test_switch_artifact_requires_matching_commit_and_hashes(self):
        with tempfile.TemporaryDirectory() as tmp:
            src, dst = Path(tmp) / "artifact", Path(tmp) / "toolkit"
            (src / "build").mkdir(parents=True)
            (src / "build/o2n-game.nso").write_bytes(b"corrupt")
            (src / "switch-manifest.json").write_text(json.dumps({
                "commit": "1" * 40, "files": {"build/o2n-game.nso": "0" * 64,
                    "build/Ounce2NX.nro": "0" * 64}}))
            with self.assertRaisesRegex(RuntimeError, "commit"):
                build.switch_binaries(dst, artifact=src, commit="2" * 40)
            with self.assertRaisesRegex(RuntimeError, "SHA-256"):
                build.switch_binaries(dst, artifact=src, commit="1" * 40)
            self.assertFalse((dst / "build/o2n-game.nso").exists())

    def test_source_archive_matches_local_changes_and_refuses_dirty_release(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, out = Path(tmp) / "repo", Path(tmp) / "source.zip"
            root.mkdir()
            subprocess.run(["git", "init", "-q", root], check=True)
            (root / "README.md").write_text("original")
            (root / "tools/engine").mkdir(parents=True)
            (root / "tools/engine/o2n_engine.py").write_text("# fixture engine")
            subprocess.run(["git", "-C", root, "add", "."], check=True)
            subprocess.run(["git", "-C", root, "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                            "commit", "-qm", "fixture"], check=True)
            head = subprocess.check_output(["git", "-C", root, "rev-parse", "HEAD"], text=True).strip()
            clean, clean_base = build.write_source(root, out, "owner/project", release=True)
            self.assertEqual((clean, clean_base), (head, head))
            with zipfile.ZipFile(out) as z:
                self.assertEqual(z.comment.decode(), head)
            (root / "README.md").write_text("local source")
            with self.assertRaisesRegex(RuntimeError, "clean"):
                build.write_source(root, out, "owner/project", release=True)
            commit, base = build.write_source(root, out, "owner/project", release=False)
            self.assertEqual(base, head)
            self.assertNotEqual(commit, head)
            self.assertEqual(len(commit), 40)
            with zipfile.ZipFile(out) as z:
                self.assertEqual(z.read("project-" + commit + "/README.md"), b"local source")
            fetch_spec = importlib.util.spec_from_file_location("fetch", Path(__file__).parents[2] / "tools/engine/o2n_fetch.py")
            fetch = importlib.util.module_from_spec(fetch_spec)
            fetch_spec.loader.exec_module(fetch)
            work, target = Path(tmp) / "work", Path(tmp) / "installed"
            work.mkdir()
            fetch.install_source(out, commit, str(target), str(work), {"commit": commit}, "test source")
            self.assertEqual((target / "README.md").read_text(), "local source")

    def test_toolkit_uses_the_linux_manifest_format_for_windows(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree, out = Path(tmp) / "tree", Path(tmp) / "toolkit.zip"
            (tree / "external/bin").mkdir(parents=True)
            (tree / "build").mkdir()
            (tree / "external/bin/o2n-uam.exe").write_bytes(b"compiler")
            (tree / "build/o2n-game.nso").write_bytes(b"runtime")
            (tree / "README.md").write_text("not a tool")
            build.write_toolkit(tree, out, "1" * 40, {"source": "hacbrewpack-source.zip"})
            with zipfile.ZipFile(out) as z:
                m = json.loads(z.read("manifest.json"))
                self.assertEqual((m["os"], m["arch"], m["commit"]), ("windows", "x86_64", "1" * 40))
                self.assertNotIn("README.md", z.namelist())
                self.assertEqual(m["files"]["external/bin/o2n-uam.exe"], hashlib.sha256(b"compiler").hexdigest())

    def test_windows_checksums_preserve_linux_assets(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            (out / "SHA256SUMS").write_text("abc  linux.AppImage\n")
            binary = out / "windows.zip"
            binary.write_bytes(b"windows")
            build.write_checksums(out, [binary])
            entries = dict((line.split()[1], line.split()[0]) for line in (out / "SHA256SUMS").read_text().splitlines())
            self.assertEqual(entries["linux.AppImage"], "abc")
            self.assertEqual(entries["windows.zip"], hashlib.sha256(b"windows").hexdigest())

    @unittest.skipUnless(shutil.which("x86_64-w64-mingw32-gcc"), "requires MinGW-w64")
    def test_dll_bundle_follows_transitive_imports_and_refuses_missing_dlls(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            libs, app = root / "libs", root / "app with accents é"
            libs.mkdir()
            app.mkdir()
            leaf = root / "leaf.c"
            leaf.write_text("__declspec(dllexport) int leaf(void) { return 7; }")
            subprocess.run(["x86_64-w64-mingw32-gcc", "-shared", str(leaf), "-o", str(libs / "leaf.dll"),
                            "-Wl,--out-implib," + str(libs / "libleaf.a")], check=True)
            parent = root / "parent.c"
            parent.write_text("int leaf(void); __declspec(dllexport) int parent(void) { return leaf(); }")
            subprocess.run(["x86_64-w64-mingw32-gcc", "-shared", str(parent), "-L" + str(libs), "-lleaf",
                            "-o", str(libs / "parent.dll"), "-Wl,--out-implib," + str(libs / "libparent.a")], check=True)
            main = root / "main.c"
            main.write_text("int parent(void); int main(void) { return parent(); }")
            subprocess.run(["x86_64-w64-mingw32-gcc", str(main), "-L" + str(libs), "-lparent",
                            "-o", str(app / "check.exe")], check=True)
            build.bundle_dlls(app, [libs])
            self.assertTrue((app / "parent.dll").is_file())
            self.assertTrue((app / "leaf.dll").is_file())
            (app / "leaf.dll").unlink()
            (libs / "leaf.dll").unlink()
            with self.assertRaisesRegex(RuntimeError, "leaf.dll"):
                build.bundle_dlls(app, [libs])


if __name__ == "__main__":
    unittest.main()
