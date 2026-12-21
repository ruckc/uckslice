// libslic3r's SVG import calls NanoSVG, but upstream only compiles its implementation into the GUI
// (slic3r/GUI/BitmapCache.cpp). The headless build provides it here.
#include <cstdio>
#include <cstring>
#include <cmath>
#define NANOSVG_IMPLEMENTATION
#include "nanosvg/nanosvg.h"
