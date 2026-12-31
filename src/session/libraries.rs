//! User-selected logical library roots. Relative bindings are process-relative,
//! not relative to the Xumi file that first imports the key.
use serde::de::{self, Deserializer, MapAccess, Visitor};
use std::collections::{BTreeMap, BTreeSet};
use std::fmt;
use std::path::Path;

pub(crate) type Paths = BTreeMap<String, String>;

pub(crate) fn add(paths: &mut Paths, key: &str, file: &str) -> Result<(), String> {
    if !xumi::project::valid_library_key(key) || paths.contains_key(key) {
        return Err(format!("invalid or duplicate library key {key:?}"));
    }
    if !file.ends_with(".xum")
        || Path::new(file).extension().is_none()
        || file.chars().any(char::is_control)
    {
        return Err(format!(
            "expected a .xum library entry for {key}, got {file:?}"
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
            f.write_str("an object mapping logical library keys to .xum files")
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

pub(crate) fn validate_root(path: &str) -> Result<(), String> {
    if path.is_empty() || path == "-" || path.chars().any(char::is_control) {
        return Err(format!("invalid library root {path:?}"));
    }
    Ok(())
}

pub(crate) fn probe(file: &str) -> std::io::Result<bool> {
    // A dangling index symlink is an invalid input, not an absent alternative.
    match std::fs::symlink_metadata(file) {
        Ok(info) if info.is_file() || (info.is_symlink() && std::fs::metadata(file)?.is_file()) => {
            Ok(true)
        }
        Ok(_) => Err(std::io::Error::other("expected a regular library index")),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(false),
        Err(e) => Err(e),
    }
}

/// Per-load selection. The ordinary exact-binding path borrows its map.
/// Remember even the absent candidates for output protection and replay.
pub(crate) struct Selection<'a> {
    pub bindings: std::borrow::Cow<'a, Paths>,
    pub candidates: BTreeMap<String, bool>,
    pub error: Option<xumi::Error>,
}

impl<'a> Selection<'a> {
    pub(crate) fn inventory(
        &self,
        sources: &BTreeMap<String, String>,
        target: &str,
    ) -> xumi::Result<serde_json::Value> {
        match target {
            "sources" => xumi::project::source_manifest_with_libraries(sources, &self.bindings),
            "source-graph" => xumi::project::source_graph_with_libraries(sources, &self.bindings),
            _ => unreachable!("expected a source inventory"),
        }
    }

    pub(crate) fn load<E>(
        sources: &mut Paths,
        exact: &'a Paths,
        roots: &[String],
        mut exists: impl FnMut(&str, &str, xumi::Span) -> Result<bool, E>,
        read: impl FnMut(&str, &str, xumi::Span) -> Result<String, E>,
    ) -> Result<Self, E> {
        let mut selection = Self {
            bindings: std::borrow::Cow::Borrowed(exact),
            candidates: BTreeMap::new(),
            error: None,
        };
        xumi::project::load_imports_with_resolver(
            sources,
            |key, caller, at| {
                if let Some(file) = selection.bindings.get(key) {
                    return Ok(Some(file.clone()));
                }
                if roots.is_empty() || selection.error.is_some() {
                    return Ok(None);
                }
                // Logical keys are already dot-separated ASCII identifiers.
                let suffix = format!("{}.xum", key.replace('.', "/"));
                let paths: BTreeSet<_> = roots
                    .iter()
                    .map(|root| {
                        let path = Path::new(root).join(&suffix);
                        xumi::project::source_path(path.to_str().expect("UTF-8 library path"))
                    })
                    .collect();
                let mut matches = Vec::new();
                for path in &paths {
                    // Overlapping roots can yield the same path for distinct
                    // keys. Live lookup and replay both consume it only once.
                    use std::collections::btree_map::Entry;
                    let present = match selection.candidates.entry(path.clone()) {
                        Entry::Occupied(e) => *e.get(),
                        Entry::Vacant(e) => *e.insert(exists(path, caller, at)?),
                    };
                    if present {
                        matches.push(path.clone());
                    }
                }
                if let [path] = &matches[..] {
                    selection
                        .bindings
                        .to_mut()
                        .insert(key.to_owned(), path.clone());
                    return Ok(Some(path.clone()));
                }
                let (code, message) = if matches.is_empty() {
                    (
                        "E_IMPORT",
                        format!("unbound library {key}, tried {paths:?}"),
                    )
                } else {
                    (
                        "E_LIBRARY",
                        format!("ambiguous library {key}, found {matches:?}"),
                    )
                };
                let mut error = xumi::Error::new(at, code, message);
                error.source = Some(caller.to_owned());
                selection.error = Some(error);
                Ok(None)
            },
            read,
        )?;
        Ok(selection)
    }
}
