"""Reject the actual WinBoat OpenGL 1.1 string before NanoVG is called."""
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]


class GraphicsTests(unittest.TestCase):
    def test_requires_desktop_opengl_32(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, exe = Path(tmp) / "test.cpp", Path(tmp) / "test"
            source.write_text('''#include "graphics.hpp"
#include <cassert>
int main() {
  using o2n::gui::supportsDesktopGL;
  assert(!supportsDesktopGL("1.1.0"));
  assert(!supportsDesktopGL("3.1 Mesa"));
  assert(!supportsDesktopGL(nullptr));
  assert(!supportsDesktopGL("OpenGL ES 3.2"));
  assert(supportsDesktopGL("3.2.0"));
  assert(supportsDesktopGL("4.5 (Core Profile) Mesa 26.3.1"));
  assert(supportsDesktopGL("4.6.0 NVIDIA"));
}''')
            subprocess.run(["g++", "-std=c++17", "-I", str(ROOT / "src/gui"), str(source), "-o", str(exe)], check=True)
            subprocess.run([str(exe)], check=True)


if __name__ == "__main__":
    unittest.main()
