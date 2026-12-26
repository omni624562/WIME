// wime-claude.exe has windows of its own: its manifest asks for the current
// common controls and sharp text on every monitor.
fn main() {
    let manifest = "src/bin/wime-claude/app.manifest";
    println!("cargo:rerun-if-changed=build.rs");
    println!("cargo:rerun-if-changed={manifest}");
    if std::env::var("CARGO_CFG_TARGET_ENV").as_deref() == Ok("msvc") {
        let dir = std::env::var("CARGO_MANIFEST_DIR").unwrap();
        println!("cargo:rustc-link-arg-bin=wime-claude=/MANIFEST:EMBED");
        println!("cargo:rustc-link-arg-bin=wime-claude=/MANIFESTUAC:NO");
        println!("cargo:rustc-link-arg-bin=wime-claude=/MANIFESTINPUT:{dir}/{manifest}");
    }
}
