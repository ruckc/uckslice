// C ABI around libslic3r for the uckslice slicer service. One call slices one model; no global state is kept
// between calls other than libslic3r's own (so callers must not run two slices at once in one process).
#pragma once
#define UCK_API __attribute__((visibility("default")))
#ifdef __cplusplus
extern "C" {
#endif

typedef struct uck_slice_request {
    const char*        model_path;       // .stl / .3mf / .obj file (extension decides the loader)
    const char* const* config_paths;     // flat Orca preset JSON files, applied in order (machine, process, filament)
    int                n_config_paths;
    const char*        overrides_path;   // optional JSON object {key: string|[strings]} applied last; may be NULL
    const char*        out_gcode_path;   // where the G-code is written
    int                center_on_bed;    // non-zero: move the model to the middle of the printable area
} uck_slice_request;

// 0 on success. On failure returns non-zero and writes a message to `err`. On success `stats` receives a small JSON object
// (estimated time in seconds, filament used in mm and g, layer count). Both buffers are always NUL terminated.
UCK_API int uck_slice(const uck_slice_request* req, char* err, unsigned long err_len, char* stats, unsigned long stats_len);

UCK_API const char* uck_version(void);

#ifdef __cplusplus
}
#endif
