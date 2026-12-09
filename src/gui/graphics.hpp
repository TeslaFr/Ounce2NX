#pragma once

#include <cstdio>

namespace o2n::gui
{
inline bool supportsDesktopGL(const char* version)
{
    int major = 0, minor = 0;
    return version && std::sscanf(version, "%d.%d", &major, &minor) == 2 &&
           (major > 3 || (major == 3 && minor >= 2));
}

// Select a working Windows renderer before borealis calls GL3 functions.
bool prepareGraphics();
}
