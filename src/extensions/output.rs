//! Publish verified files in one rename, without exposing partial results.
use std::fs;
use std::path::{Path, PathBuf};

pub(crate) fn output_error(e: std::io::Error) -> String {
    format!("E_OUTPUT: {e}")
}

pub(crate) struct Staging<'a> {
    pub scratch: PathBuf,
    pub products: PathBuf,
    out: &'a Path,
}

impl<'a> Staging<'a> {
    pub fn new(out: &'a Path) -> Result<Self, String> {
        if out.symlink_metadata().is_ok() {
            return Err(format!(
                "E_OUTPUT: expected a new directory {}",
                out.display()
            ));
        }
        Self::prepare(out)
    }

    /// Rebuild beside an existing delivery without publishing a replacement.
    pub(crate) fn rebuild(out: &'a Path) -> Result<Self, String> {
        if !out.symlink_metadata().is_ok_and(|m| m.is_dir()) {
            return Err(format!(
                "E_OUTPUT: expected an existing directory {}",
                out.display()
            ));
        }
        Self::prepare(out)
    }

    fn prepare(out: &'a Path) -> Result<Self, String> {
        let parent = crate::containing_dir(out);
        fs::create_dir_all(parent).map_err(output_error)?;
        let scratch = parent
            .canonicalize()
            .map_err(output_error)?
            .join(format!(".xumi-extensions-{}", std::process::id()));
        fs::create_dir(&scratch).map_err(output_error)?;
        let stage = Self {
            products: scratch.join("products"),
            scratch,
            out,
        };
        fs::create_dir(&stage.products).map_err(output_error)?;
        Ok(stage)
    }

    pub fn publish(self) -> Result<(), String> {
        #[cfg(target_os = "linux")]
        {
            use rustix::fs::{renameat_with, RenameFlags, CWD};
            renameat_with(CWD, &self.products, CWD, self.out, RenameFlags::NOREPLACE)
                .map_err(|e| output_error(e.into()))
        }
        #[cfg(not(target_os = "linux"))]
        fs::rename(&self.products, self.out).map_err(output_error)
    }
}

impl Drop for Staging<'_> {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.scratch);
    }
}
