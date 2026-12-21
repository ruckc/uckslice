# Built inside the OrcaSlicer fork tree (copied to src/uck/ by engine/slicer/Dockerfile).
add_library(uckslicer SHARED uck_slicer.cpp nanosvg_impl.cpp)
target_include_directories(uckslicer PRIVATE ${CMAKE_SOURCE_DIR}/deps_src)
target_link_libraries(uckslicer PRIVATE libslic3r)
set_target_properties(uckslicer PROPERTIES CXX_VISIBILITY_PRESET hidden)
