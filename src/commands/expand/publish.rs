use super::{digest, sidecar, Generated, Map};
use crate::{containing_dir, source_id, DesignArgs, Files, Project};
use std::collections::BTreeSet;
use std::fs;
use std::io::{self, Write};
use std::path::{Path, PathBuf};

fn io_error(path: &Path, error: impl std::fmt::Display) -> String {
    format!("{}: E_OUTPUT: {error}", path.display())
}

fn regular(path: &Path) -> Result<bool, String> {
    match fs::symlink_metadata(path) {
        Ok(meta) if meta.is_file() => Ok(true),
        Ok(_) => Err(io_error(path, "expected a regular file")),
        Err(e) if e.kind() == io::ErrorKind::NotFound => Ok(false),
        Err(e) => Err(io_error(path, e)),
    }
}

fn read(path: &Path) -> Result<Vec<u8>, String> {
    fs::read(path).map_err(|e| io_error(path, e))
}

// Stage in the output directory, so relative imports resolve exactly as they
// will after publication. Only a file we successfully created can be removed.
struct Staged(PathBuf);

impl Staged {
    fn write(dest: &Path, content: &[u8]) -> Result<Self, String> {
        let suffix = dest.extension().unwrap().to_str().unwrap();
        let path = dest.with_file_name(format!(".xumi-generation-{}.{suffix}", std::process::id()));
        if path == dest {
            return Err(io_error(dest, "reserved staging name"));
        }
        let mut file = fs::File::create_new(&path).map_err(|e| io_error(&path, e))?;
        let stage = Self(path);
        file.write_all(content).map_err(|e| io_error(&stage.0, e))?;
        Ok(stage)
    }

    fn publish(self, path: &Path) -> Result<(), String> {
        fs::rename(&self.0, path).map_err(|e| io_error(path, e))?;
        Ok(())
    }
}

impl Drop for Staged {
    fn drop(&mut self) {
        let _ = fs::remove_file(&self.0);
    }
}

impl Generated {
    // Diagnostics can contain a complete cycle, with several generated and
    // library locations. Retain every distinct generated line in path order.
    fn diagnostic(&self, source: &str, dest: &str, message: &str) -> String {
        let mut seen = BTreeSet::new();
        let mut sites = String::new();
        for (position, _) in message.match_indices(&format!("{source}:")) {
            if position != 0 && !message[..position].ends_with([' ', '(']) {
                continue;
            }
            let Some((n, _)) = message[position + source.len() + 1..].split_once(':') else {
                continue;
            };
            let Ok(n) = n.parse::<usize>() else { continue };
            if !seen.insert(n) {
                continue;
            }
            let spans = &self.map.spans;
            if let Some(site) = spans.get(spans.partition_point(|span| span.end < n)) {
                let point = if let Some(axes) = &site.axes {
                    axes.iter()
                        .zip(&site.coordinate)
                        .map(|(key, value)| format!("{key}={value}"))
                        .collect::<Vec<_>>()
                        .join(", ")
                } else {
                    format!("{} {:?}", site.role, site.coordinate)
                };
                sites.push_str(&format!(
                    "{}:{} [{point}] (generated line {n})\n",
                    site.template, site.line
                ));
            }
        }
        sites + &message.replace(source, dest)
    }

    fn verify(&self, source: &Path, dest: &Path, mut design: DesignArgs) -> Result<(), String> {
        design.libs.sort();
        let top = source.to_str().unwrap();
        let output = dest.to_str().unwrap();
        let files = Files {
            top: top.to_owned(),
            libs: design.libs,
            libraries: design.libraries,
            library_roots: design.library_roots,
            extensions: None,
            output: Some(output.to_owned()),
            timing: design.timing,
            images: design.images,
        };
        let (build, _) = files
            .build(&mut Project::default(), &design.params, std::iter::empty())
            .map_err(|e| format!("E_COMPILER: {}", self.diagnostic(top, output, &e)))?;
        for (path, _) in build.source_files() {
            if path != top && source_id(Path::new(path)) == source_id(dest) {
                return Err(io_error(
                    dest,
                    format!("destination aliases library input {path}"),
                ));
            }
        }
        for notice in build.notices() {
            eprintln!("{}", self.diagnostic(top, output, &notice.to_string()));
        }
        Ok(())
    }

    pub(super) fn publish(
        &self,
        template: &Path,
        dest: &Path,
        check: bool,
        design: Option<DesignArgs>,
    ) -> Result<(), String> {
        let map = sidecar(dest);
        let mut mapping = serde_json::to_vec(&self.map).map_err(|e| io_error(&map, e))?;
        mapping.push(b'\n');
        let guard = || {
            let exists = regular(dest)?;
            if exists != regular(&map)? {
                return Err(io_error(dest, "incomplete generated pair"));
            }
            if !exists {
                return Ok(false);
            }
            if [dest, &map]
                .iter()
                .any(|path| source_id(path) == source_id(template))
            {
                return Err(io_error(dest, "destination aliases input"));
            }
            let data = read(dest)?;
            let bytes = read(&map)?;
            let prior: Map = serde_json::from_slice(&bytes).map_err(|e| io_error(&map, e))?;
            if prior.version != 1
                || prior.file != self.map.file
                || prior.sha256 != digest(&data)
                || prior.generator != self.map.generator
                || prior.parameters.is_some() != self.map.parameters.is_some()
                || !prior.templates.keys().eq(self.map.templates.keys())
            {
                return Err(io_error(
                    dest,
                    "output changed or belongs to another template",
                ));
            }
            Ok(self.text.as_bytes() == data && bytes == mapping)
        };
        let matches = guard()?;
        if check {
            if !matches {
                return Err(format!(
                    "{}: E_STALE: regenerate Xumi and its source map",
                    dest.display()
                ));
            }
            if let Some(args) = design {
                self.verify(dest, dest, args)?;
            }
            return Ok(());
        }
        fs::create_dir_all(containing_dir(dest)).map_err(|e| io_error(dest, e))?;
        let source = Staged::write(dest, self.text.as_bytes())?;
        let metadata = Staged::write(&map, &mapping)?;
        if let Some(args) = design {
            self.verify(&source.0, dest, args)?;
        }
        guard()?;
        source.publish(dest)?;
        metadata.publish(&map)
    }
}
