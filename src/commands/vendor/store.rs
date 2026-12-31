//! Check every object before publishing any of them. Never patch a dirty tree.
use super::{digest, failure, Files, Paths, Result};
use std::collections::BTreeSet;
use std::fs;
use std::io;
use std::path::{Path, PathBuf};

pub(super) fn cache_path(root: &Path, cache: &Path) -> Result<PathBuf> {
    let invalid = || {
        failure(
            "E_VENDOR_PATH",
            format!("unsafe cache path: {}", cache.display()),
        )
    };
    let path = crate::source_key(&std::path::absolute(cache).map_err(|_| invalid())?);
    if path == root
        || path.starts_with(root.join("vendor"))
        || path.starts_with(root.join("vendor.lock"))
        || path.iter().any(|c| c == ".git")
    {
        return Err(invalid());
    }
    for parent in path.ancestors() {
        match fs::symlink_metadata(parent) {
            Ok(meta) if meta.is_dir() => (),
            Err(e) if e.kind() == io::ErrorKind::NotFound => (),
            _ => return Err(invalid()),
        }
    }
    Ok(path)
}

pub(super) fn read(path: &Path, code: &str) -> Result<Option<Vec<u8>>> {
    let error = |e: io::Error| failure(code, format!("{}: {e}", path.display()));
    let meta = match fs::symlink_metadata(path) {
        Err(e) if e.kind() == io::ErrorKind::NotFound => return Ok(None),
        m => m.map_err(error)?,
    };
    #[cfg(unix)]
    let linked = std::os::unix::fs::MetadataExt::nlink(&meta) != 1;
    #[cfg(not(unix))]
    let linked = false;
    if !meta.is_file() || linked {
        return Err(failure(
            code,
            format!("{}: expected an ordinary, unlinked file", path.display()),
        ));
    }
    fs::read(path).map(Some).map_err(error)
}

pub(super) fn inventory(root: &Path) -> Result<Option<Paths>> {
    let base = root.join("vendor");
    let dirty = |e: io::Error| failure("E_VENDOR_DIRTY", format!("{}: {e}", base.display()));
    let mut result = Paths::new();
    let mut dirs = vec![base.clone()];
    while let Some(dir) = dirs.pop() {
        match fs::symlink_metadata(&dir) {
            Err(e) if dir == base && e.kind() == io::ErrorKind::NotFound => return Ok(None),
            Ok(m) if !m.is_dir() => {
                return Err(failure(
                    "E_VENDOR_DIRTY",
                    format!("expected a real directory: {}", dir.display()),
                ))
            }
            m => {
                m.map_err(dirty)?;
            }
        }
        let mut entries = fs::read_dir(&dir).map_err(dirty)?.peekable();
        if entries.peek().is_none() {
            return Err(failure(
                "E_VENDOR_DIRTY",
                format!("unmanaged empty directory: {}", dir.display()),
            ));
        }
        for entry in entries {
            let entry = entry.map_err(dirty)?;
            let path = entry.path();
            if entry.file_type().map_err(dirty)?.is_dir() {
                dirs.push(path);
            } else {
                let name = path
                    .strip_prefix(&base)
                    .unwrap()
                    .to_str()
                    .ok_or_else(|| failure("E_VENDOR_DIRTY", "non-UTF-8 path in vendor/"))?;
                let data = read(&path, "E_VENDOR_DIRTY")?
                    .ok_or_else(|| failure("E_VENDOR_DIRTY", format!("removed: {name}")))?;
                result.insert(name.replace(std::path::MAIN_SEPARATOR, "/"), digest(&data));
            }
        }
    }
    Ok(Some(result))
}

/// Always create a fresh private directory, on the destination filesystem.
pub(super) struct Scratch(pub PathBuf);

impl Scratch {
    pub fn new(parent: &Path, purpose: &str) -> io::Result<Self> {
        let mut builder = fs::DirBuilder::new();
        #[cfg(unix)]
        std::os::unix::fs::DirBuilderExt::mode(&mut builder, 0o700);
        for sequence in 0u64.. {
            let path = parent.join(format!(".xumi-{purpose}-{}-{sequence}", std::process::id()));
            match builder.create(&path) {
                Err(e) if e.kind() == io::ErrorKind::AlreadyExists => continue,
                result => return result.map(|_| Self(path)),
            }
        }
        unreachable!()
    }
}

impl Drop for Scratch {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

pub(super) fn blobs(cache: &Path, hashes: &Paths, mut fetched: Option<Files>) -> Result<Files> {
    let error = |e: io::Error| failure("E_VENDOR_CACHE", format!("{}: {e}", cache.display()));
    let mut missing = BTreeSet::new();
    let mut contents = Files::new();
    for (name, hash) in hashes {
        let data = match read(&cache.join(hash), "E_VENDOR_CACHE")? {
            Some(data) => {
                if digest(&data) != *hash {
                    return Err(failure(
                        "E_VENDOR_CACHE",
                        format!("{name}: invalid cached content {hash}"),
                    ));
                }
                data
            }
            None => {
                missing.insert(hash);
                fetched
                    .as_mut()
                    .and_then(|files| files.remove(name))
                    .ok_or_else(|| {
                        failure(
                            "E_VENDOR_CACHE",
                            format!("{name}: missing cache entry {hash}"),
                        )
                    })?
            }
        };
        contents.insert(name.clone(), data);
    }
    if !missing.is_empty() {
        fs::create_dir_all(cache).map_err(error)?;
        let tmp = Scratch::new(cache, "cache").map_err(error)?;
        for (name, hash) in hashes {
            if missing.remove(hash) {
                let path = tmp.0.join(hash);
                fs::write(&path, &contents[name]).map_err(error)?;
                // Do not overwrite an entry created by another writer.
                fs::hard_link(&path, cache.join(hash)).map_err(error)?;
                fs::remove_file(path).map_err(error)?;
            }
        }
    }
    Ok(contents)
}

pub(super) fn publish(
    root: &Path,
    contents: Option<&Files>,
    lock: Option<&[u8]>,
    installed: bool,
    recheck: impl FnOnce() -> Result<()>,
) -> Result<()> {
    let error = |e: io::Error| {
        failure(
            "E_VENDOR",
            format!("{}: installation failed: {e}", root.display()),
        )
    };
    let tmp = Scratch::new(root, "stage").map_err(error)?;
    let vendor = root.join("vendor");
    let previous = tmp.0.join("previous");
    let new = tmp.0.join("new");
    let staged_lock = tmp.0.join("lock");
    if let Some(files) = contents {
        for (name, data) in files {
            let path = new.join(name);
            fs::create_dir_all(path.parent().unwrap()).map_err(error)?;
            fs::write(path, data).map_err(error)?;
        }
    }
    if let Some(data) = lock {
        fs::write(&staged_lock, data).map_err(error)?;
    }
    recheck()?;
    let save = contents.is_some() && installed;
    if save {
        fs::rename(&vendor, &previous).map_err(error)?;
    }
    let mut moved = false;
    let result = (|| -> io::Result<()> {
        if contents.is_some() {
            fs::rename(&new, &vendor)?;
            moved = true;
        }
        if lock.is_some() {
            fs::rename(&staged_lock, root.join("vendor.lock"))?;
        }
        Ok(())
    })();
    if let Err(cause) = result {
        let restore = (|| -> io::Result<()> {
            if moved {
                fs::rename(&vendor, &new)?;
            }
            if save {
                fs::rename(&previous, &vendor)?;
            }
            Ok(())
        })();
        if let Err(e) = restore {
            let message = format!(
                "{cause}; rollback failed: {e}; retained {}",
                tmp.0.display()
            );
            std::mem::forget(tmp);
            return Err(failure("E_VENDOR", message));
        }
        return Err(error(cause));
    }
    Ok(())
}
