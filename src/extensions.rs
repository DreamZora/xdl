//! Shared package data and validation. Only explicit commands launch tools.
mod bind;
mod contract;
pub(crate) mod output;
mod registry;
mod schema;
mod scope;
pub(crate) mod tasks;
mod tool;
pub(crate) use tool::native_tool;

use serde_json::Value;
use sha2::{Digest, Sha256};
use std::collections::{BTreeMap, BTreeSet};
use std::io::Read;
use std::path::{Path, PathBuf};

/// For a normalized, absolute path from the registry, a successful kernel
/// walk without links proves that canonicalization would return it unchanged.
/// Never add O_NOFOLLOW here: with O_PATH it accepts the final link itself.
/// A failed probe (including an older kernel) leaves the original check in charge.
fn resolved_without_links(path: &Path) -> bool {
    debug_assert!(path.is_absolute() && crate::source_key(path).as_os_str() == path.as_os_str());
    #[cfg(target_os = "linux")]
    {
        use rustix::fs::{openat2, Mode, OFlags, ResolveFlags, CWD};
        openat2(
            CWD,
            path,
            OFlags::PATH | OFlags::CLOEXEC,
            Mode::empty(),
            ResolveFlags::NO_SYMLINKS,
        )
        .is_ok()
    }
    #[cfg(not(target_os = "linux"))]
    false
}

struct Package {
    schema: u8,
    tasks: BTreeMap<String, tasks::Task>,
    legacy: BTreeSet<String>,
    directory: PathBuf,
    files: BTreeMap<String, PathBuf>,
    libraries: BTreeMap<String, PathBuf>,
    dependencies: BTreeSet<String>,
    hashes: BTreeMap<PathBuf, String>,
    bindings: BTreeMap<String, Value>,
}

pub(crate) struct Registry {
    roots: BTreeSet<String>,
    packages: BTreeMap<String, Package>,
    pub(crate) lock: Value,
}

fn hex(bytes: &[u8]) -> String {
    use std::fmt::Write;
    let mut result = String::with_capacity(bytes.len() * 2);
    for byte in bytes {
        write!(&mut result, "{byte:02x}").unwrap();
    }
    result
}

pub(crate) fn hash(bytes: impl AsRef<[u8]>) -> String {
    hex(&Sha256::digest(bytes))
}

pub(crate) fn digest(path: &Path) -> Result<String, String> {
    let mut input = std::fs::File::open(path).map_err(|e| format!("{}: {e}", path.display()))?;
    let mut section = vec![0u8; 65536];
    let mut h = Sha256::new();
    loop {
        let n = input
            .read(&mut section)
            .map_err(|e| format!("{}: {e}", path.display()))?;
        if n == 0 {
            return Ok(hex(&h.finalize()));
        }
        h.update(&section[..n]);
    }
}

/// Private keys are available to the resolver. Scope checks below grant access
/// to the requester per import edge, even for uninstantiated library members.
pub(crate) fn load(
    dirs: &[String],
    libraries: &mut BTreeMap<String, String>,
) -> Result<Option<Registry>, String> {
    if dirs.is_empty() {
        return Ok(None);
    }
    let registry = registry::load(dirs)?;
    for (prefix, package) in &registry.packages {
        for (short, path) in &package.libraries {
            let key = format!("{prefix}.{short}");
            let entry = path
                .to_str()
                .ok_or_else(|| format!("E_EXTENSION: non-UTF-8 path for {key}"))?;
            crate::libraries::add(libraries, &key, entry)
                .map_err(|e| format!("E_EXTENSION: {e}"))?;
        }
    }
    Ok(Some(registry))
}

impl Registry {
    pub(crate) fn validate(&self, graph: &Value) -> Result<BTreeMap<String, String>, String> {
        scope::validate(self, graph)
    }
}
impl Registry {
    pub(crate) fn check_sources<'a>(
        &self,
        paths: impl Iterator<Item = &'a String>,
    ) -> Result<(), String> {
        let mut explicit = BTreeMap::new();
        for path in paths {
            // A diskless editor buffer cannot be an alias of an existing file.
            if let Ok(id) = crate::file_id(path) {
                explicit.insert(id, path);
            }
        }
        for package in self.packages.values() {
            for file in package.hashes.keys() {
                let id = crate::file_id(file)
                    .map_err(|e| format!("{}: E_CHANGED: {e}", file.display()))?;
                if let Some(path) = explicit.get(&id) {
                    return Err(format!(
                        "{path}: E_EXTENSION: use a public library import for package input {}",
                        file.display()
                    ));
                }
            }
        }
        Ok(())
    }

    pub(crate) fn check_lock(&self, path: &str) -> Result<(), String> {
        registry::check_lock(&self.lock, path)
    }

    pub(crate) fn recheck(&self, dirs: &[String], locked: Option<&str>) -> Result<(), String> {
        let again = registry::load(dirs).map_err(|e| format!("E_CHANGED: {e}"))?;
        if again.lock != self.lock {
            return Err("E_CHANGED: extension package changed during execution".into());
        }
        if let Some(path) = locked {
            again.check_lock(path)?;
        }
        Ok(())
    }

    /// Include even unused models and tool inputs in overwrite protection.
    pub(crate) fn protect(&self, dest: &str) -> Result<(), String> {
        if !Path::new(dest).exists() {
            return Ok(());
        }
        let output = crate::file_id(dest).map_err(|e| format!("{dest}: {e}"))?;
        for path in self.packages.values().flat_map(|p| p.hashes.keys()) {
            if crate::file_id(path).map_err(|e| format!("{}: E_CHANGED: {e}", path.display()))?
                == output
            {
                return Err(format!(
                    "E_EXTENSION: output would overwrite input {}",
                    path.display()
                ));
            }
        }
        Ok(())
    }
}
