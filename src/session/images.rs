//! Explicit name-to-file bindings. Replay uses the embedded manifest and only
//! checks actual file identities when --verify-files is selected.
use serde::de::{self, Deserializer, MapAccess, Visitor};
use std::collections::{BTreeMap, BTreeSet};
use std::fmt;

pub(crate) type Paths = BTreeMap<String, String>;

pub(crate) fn add(paths: &mut Paths, name: &str, file: &str) -> Result<(), String> {
    if !super::identifier(name) || paths.contains_key(name) {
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
    // Compare literal paths for missing inputs. The loaders still report
    // individual read failures with the appropriate code and source location.
    let identity = |path: &String| crate::file_id(path).map_err(|_| path.clone());
    let mut seen: BTreeSet<_> = other.map(identity).collect();
    for file in paths.values() {
        if !seen.insert(identity(file)) {
            return Err(format!("image aliases another input {file:?}"));
        }
    }
    Ok(())
}

// Image contents carry a logical source name and the init declaration as
// secondary context. Missing bindings instead point directly at Xumi text.
pub(crate) fn source<'a>(paths: &'a Paths, top: &'a str, e: &'a xumi::Error) -> &'a str {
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
