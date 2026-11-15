//! Bake `[zones.charger]` from the repository's zones.toml into `CHARGER`
//! (OUT_DIR/zones.rs). The host reads the same file at run time (host/zones.py).

use std::env;
use std::fs;
use std::path::PathBuf;

fn int(t: &toml::Table, key: &str, what: &str) -> i64 {
    t.get(key)
        .and_then(|v| v.as_integer())
        .unwrap_or_else(|| panic!("zones.toml: {what}.{key} must be an integer"))
}

fn main() {
    let manifest = PathBuf::from(env::var("CARGO_MANIFEST_DIR").unwrap());
    let path = manifest.join("..").join("zones.toml");
    println!("cargo:rerun-if-changed={}", path.display());
    println!("cargo:rerun-if-changed=build.rs");
    let text = fs::read_to_string(&path).expect("zones.toml next to the workspace Cargo.toml");
    let doc: toml::Table = text.parse().expect("zones.toml: invalid TOML");
    let zone = doc
        .get("zones")
        .and_then(|z| z.get("charger"))
        .and_then(|z| z.as_table())
        .expect("zones.toml: no [zones.charger]");
    let rect = zone
        .get("rect")
        .and_then(|r| r.as_table())
        .expect("zones.toml: zones.charger.rect missing");

    let id = int(zone, "id", "zones.charger");
    let (x, y, w, h) = (
        int(rect, "x", "zones.charger.rect"),
        int(rect, "y", "zones.charger.rect"),
        int(rect, "w", "zones.charger.rect"),
        int(rect, "h", "zones.charger.rect"),
    );
    let margin = int(zone, "margin_mm", "zones.charger");
    let hyst = int(zone, "hysteresis_mm", "zones.charger");
    assert!((0..=255).contains(&id), "zones.charger.id must fit one byte");
    assert!(w > 0 && h > 0, "zones.charger.rect: w and h must be positive");
    assert!(margin >= 0 && hyst >= 0, "zones.charger: margins must not be negative");
    for v in [x, y, w, h, margin, hyst] {
        assert!(v.abs() < 1_000_000, "zones.charger: {v} mm is out of range");
    }

    let out = PathBuf::from(env::var_os("OUT_DIR").unwrap()).join("zones.rs");
    fs::write(
        out,
        format!(
            "/// `[zones.charger]` from zones.toml, baked in at build time.\n\
             pub const CHARGER: Zone = Zone {{ id: {id}, name: \"charger\", \
             rect: Rect {{ x: {x}, y: {y}, w: {w}, h: {h} }}, margin_mm: {margin}, hysteresis_mm: {hyst} }};\n"
        ),
    )
    .unwrap();
}
