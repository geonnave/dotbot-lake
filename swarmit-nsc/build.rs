use std::env;
use std::fs::File;
use std::path::PathBuf;

fn main() {
    // SES ships the swarmit NSC import "library" as a bare ELF relocatable
    // object named `.a`, not an actual ar archive - rustc's link-lib=static
    // needs a real archive, so wrap the object into one here. It defines the
    // veneer entry points as absolute symbols (0xFF00-0xFF78, Thumb bit set);
    // whole-archive force-includes it without relying on an archive symbol index.
    let out = PathBuf::from(env::var_os("OUT_DIR").unwrap());
    let obj = PathBuf::from(env::var("CARGO_MANIFEST_DIR").unwrap()).join("cmse_veneers.o");
    let archive = out.join("libcmse_implib.a");
    let mut builder = ar::Builder::new(File::create(&archive).unwrap());
    builder.append_path(&obj).unwrap();
    drop(builder);

    println!("cargo:rustc-link-search=native={}", out.display());
    println!("cargo:rustc-link-lib=static:+whole-archive=cmse_implib");
    println!("cargo:rerun-if-changed=cmse_veneers.o");
    println!("cargo:rerun-if-changed=build.rs");
}
