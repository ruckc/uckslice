fn main() {
    // UCK_LIB_DIR: directory containing libuckslicer.so (built from engine/slicer/shim inside the OrcaSlicer fork tree).
    if let Ok(dir) = std::env::var("UCK_LIB_DIR") {
        println!("cargo:rustc-link-search=native={dir}");
    }
    println!("cargo:rustc-link-lib=dylib=uckslicer");
    println!("cargo:rerun-if-env-changed=UCK_LIB_DIR");
}
