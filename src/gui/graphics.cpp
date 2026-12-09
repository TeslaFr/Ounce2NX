#include "graphics.hpp"

#ifdef _WIN32
#include <SDL2/SDL.h>
#include <SDL2/SDL_opengl.h>
#include <borealis/core/logger.hpp>

#include <cstdlib>
#include <filesystem>
#include <string>

#include "engine.hpp"

namespace o2n::gui
{
namespace
{
struct Probe
{
    SDL_Window* window = nullptr;
    SDL_GLContext context = nullptr;
    bool loaded = false;
    ~Probe()
    {
        if (context) SDL_GL_DeleteContext(context);
        if (window) SDL_DestroyWindow(window);
        if (loaded) SDL_GL_UnloadLibrary();
        SDL_QuitSubSystem(SDL_INIT_VIDEO);
    }
};

bool probe(std::string& detail)
{
    Probe state;
    if (SDL_InitSubSystem(SDL_INIT_VIDEO) != 0) {
        detail = SDL_GetError();
        return false;
    }
    SDL_GL_SetAttribute(SDL_GL_CONTEXT_MAJOR_VERSION, 3);
    SDL_GL_SetAttribute(SDL_GL_CONTEXT_MINOR_VERSION, 2);
    SDL_GL_SetAttribute(SDL_GL_CONTEXT_PROFILE_MASK, SDL_GL_CONTEXT_PROFILE_CORE);
    SDL_GL_SetAttribute(SDL_GL_STENCIL_SIZE, 8);
    SDL_GL_SetAttribute(SDL_GL_DOUBLEBUFFER, 1);
    // Match the pixel format borealis requests for its actual window.
    SDL_GL_SetAttribute(SDL_GL_RED_SIZE, 5);
    SDL_GL_SetAttribute(SDL_GL_GREEN_SIZE, 6);
    SDL_GL_SetAttribute(SDL_GL_BLUE_SIZE, 5);
    SDL_GL_SetAttribute(SDL_GL_ALPHA_SIZE, 0);
    SDL_GL_SetAttribute(SDL_GL_DEPTH_SIZE, 0);
    SDL_GL_SetAttribute(SDL_GL_ACCELERATED_VISUAL, 1);
    if (SDL_GL_LoadLibrary(nullptr) != 0) {
        detail = SDL_GetError();
        return false;
    }
    state.loaded = true;
    state.window = SDL_CreateWindow("Ounce2NX graphics check", SDL_WINDOWPOS_UNDEFINED,
                                    SDL_WINDOWPOS_UNDEFINED, 32, 32,
                                    SDL_WINDOW_HIDDEN | SDL_WINDOW_OPENGL);
    if (state.window) state.context = SDL_GL_CreateContext(state.window);
    if (!state.window || !state.context || SDL_GL_MakeCurrent(state.window, state.context) != 0) {
        detail = SDL_GetError();
        return false;
    }
    using GetString = const GLubyte* (APIENTRY*)(GLenum);
    auto getString = reinterpret_cast<GetString>(SDL_GL_GetProcAddress("glGetString"));
    const char* version = getString ? reinterpret_cast<const char*>(getString(GL_VERSION)) : nullptr;
    const char* renderer = getString ? reinterpret_cast<const char*>(getString(GL_RENDERER)) : nullptr;
    detail = std::string(renderer ? renderer : "unknown renderer") + "; OpenGL " +
             (version ? version : "unavailable");
    brls::Logger::info("graphics: {}", detail);
    return supportsDesktopGL(version);
}
}

bool prepareGraphics()
{
    const char* force = SDL_getenv("O2N_SOFTWARE_RENDERING");
    std::string hardware;
    if ((!force || std::string(force) != "1") && probe(hardware)) return true;

    if (!hardware.empty()) brls::Logger::warning("graphics: system renderer unavailable: {}", hardware);
    std::string software = appDir() + "/renderers/software";
    std::error_code ec;
    if (std::filesystem::is_regular_file(std::filesystem::u8path(software + "/opengl32.dll"), ec)) {
        brls::Logger::info("graphics: selecting bundled software renderer");
        // main() already selected appDir as the working directory. Keeping
        // this path ASCII avoids SDL's legacy Windows environment conversion.
        // _putenv_s updates both the CRT table SDL_getenv reads and Win32.
        _putenv_s("SDL_OPENGL_LIBRARY", "renderers/software/opengl32.dll");
        _putenv_s("GALLIUM_DRIVER", "llvmpipe");
        _putenv_s("LIBGL_ALWAYS_SOFTWARE", "1");
        const char* oldPath = SDL_getenv("PATH");
        std::string path = software + ";" + (oldPath ? oldPath : "");
        _putenv_s("PATH", path.c_str());
        std::string detail;
        if (probe(detail)) return true;
        hardware += "\nSoftware renderer: " + detail;
    }
    std::string message = "Ounce2NX needs OpenGL 3.2 or newer.\n\n" + hardware +
        "\n\nUse the Windows package with the bundled software renderer on machines without a compatible graphics driver.";
    brls::Logger::error("{}", message);
    SDL_ShowSimpleMessageBox(SDL_MESSAGEBOX_ERROR, "Ounce2NX graphics", message.c_str(), nullptr);
    return false;
}
}
#else
namespace o2n::gui { bool prepareGraphics() { return true; } }
#endif
