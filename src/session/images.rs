//! Explicit name-to-file bindings. Only the live CLI and JSONL sessions access
//! the filesystem. A replay bundle resolves these names from its own manifest.
use serde::de::{self, Deserializer, MapAccess, Visitor};
use std::collections::{BTreeMap, BTreeSet};
use std::fmt;

pub(crate) type Paths = BTreeMap<String, String>;

pub(crate) fn identifier(name: &str) -> bool {
    let mut chars = name.chars();
    chars
        .next()
        .is_some_and(|c| c == '_' || c.is_ascii_alphabetic())
        && chars.all(|c| c == '_' || c.is_ascii_alphanumeric())
}

pub(crate) fn add(paths: &mut Paths, name: &str, file: &str) -> Result<(), String> {
    if !identifier(name) || paths.contains_key(name) {
        return Err(format!("invalid or duplicate image name {name:?}"));
    }
    if file.is_empty() || file == "-" || file.contains('\0') {
        return Err(format!("invalid image path {file:?}"));
    }
    paths.insert(name.into(), file.into());
    Ok(())
}

// Recheck filesystem identities on every live request as symlinks can change.
pub(crate) fn distinct<'a>(
    paths: &Paths,
    other: impl Iterator<Item = &'a String>,
) -> Result<(), String> {
    if paths.is_empty() {
        return Ok(());
    }
    // Missing inputs are reported by their respective loaders (E_IO or
    // E_TIMING_FILE), preserving both the error code and source location.
    let mut seen: BTreeSet<_> = other.filter_map(|path| crate::file_id(path).ok()).collect();
    for file in paths.values() {
        if let Ok(id) = crate::file_id(file) {
            if !seen.insert(id) {
                return Err(format!("image aliases another input {file:?}"));
            }
        }
    }
    Ok(())
}

// Image contents carry a logical source name and the init declaration as
// secondary context. Missing bindings instead point directly at XDL text.
pub(crate) fn source<'a>(paths: &'a Paths, top: &'a str, e: &'a xdl::Error) -> &'a str {
    let file = e.source.as_deref().unwrap_or(top);
    if e.code == "E_IMAGE" && e.context.as_ref().is_some_and(|c| c.secondary.is_some()) {
        if let Some(path) = paths.get(file) {
            return path;
        }
    }
    file
}

pub(super) fn deserialize<'de, D: Deserializer<'de>>(d: D) -> Result<Paths, D::Error> {
    struct Images;
    impl<'de> Visitor<'de> for Images {
        type Value = Paths;

        fn expecting(&self, f: &mut fmt::Formatter) -> fmt::Result {
            f.write_str("an object mapping image names to paths")
        }

        fn visit_map<A: MapAccess<'de>>(self, mut map: A) -> Result<Paths, A::Error> {
            let mut paths = Paths::new();
            while let Some((name, path)) = map.next_entry::<String, String>()? {
                add(&mut paths, &name, &path).map_err(de::Error::custom)?;
            }
            Ok(paths)
        }
    }
    d.deserialize_map(Images)
}
