//! User-selected logical library roots. Relative bindings are process-relative,
//! not relative to the XDL file that first imports the key.
use serde::de::{self, Deserializer, MapAccess, Visitor};
use std::collections::BTreeMap;
use std::fmt;
use std::path::Path;

pub(crate) type Paths = BTreeMap<String, String>;

pub(crate) fn add(paths: &mut Paths, key: &str, file: &str) -> Result<(), String> {
    if !xdl::project::valid_library_key(key) || paths.contains_key(key) {
        return Err(format!("invalid or duplicate library key {key:?}"));
    }
    if !file.ends_with(".xdl")
        || Path::new(file).extension().is_none()
        || file.chars().any(char::is_control)
    {
        return Err(format!(
            "expected a .xdl library entry for {key}, got {file:?}"
        ));
    }
    paths.insert(key.into(), file.into());
    Ok(())
}

// A derived map decoder would silently keep only the last duplicate binding.
pub(super) fn deserialize<'de, D: Deserializer<'de>>(d: D) -> Result<Paths, D::Error> {
    struct Libraries;
    impl<'de> Visitor<'de> for Libraries {
        type Value = Paths;

        fn expecting(&self, f: &mut fmt::Formatter) -> fmt::Result {
            f.write_str("an object mapping logical library keys to .xdl files")
        }

        fn visit_map<A: MapAccess<'de>>(self, mut map: A) -> Result<Paths, A::Error> {
            let mut paths = Paths::new();
            while let Some((key, entry)) = map.next_entry::<String, String>()? {
                add(&mut paths, &key, &entry).map_err(de::Error::custom)?;
            }
            Ok(paths)
        }
    }
    d.deserialize_map(Libraries)
}
