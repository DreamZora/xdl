//! Read explicit inputs once. Paths used for a report remain pinned through publication.
use super::*;
use crate::{DesignArgs, Files};
use serde::Deserialize;
use sha2::{Digest, Sha256};

pub(super) const HELP: &str = "\
xumi timing SOURCE.xum|PROJECT.toml [--target TARGET.toml] [--relation DUAL.toml]
xumi clockpaths SOURCE.xum --target TARGET.toml --relation CROSSING.toml
  [--timing FILE.xumt]... [--lib FILE]... [--library KEY=FILE]... [-P NAME=VALUE]...
  --export-only | --liberty DIR|FILE... --yosys FILE --abc FILE --sta FILE [--corner NAME]...
  [--check-sdc FILE] (--out EMPTY_DIR | --verify-report report.json)
Repeat --liberty for individual Liberty files, including the map corner.
--export-only writes single-clock SDC without invoking external tools.
Exit: 0 met/checked/exported, 1 violations, 2 input/tool/coverage error, 3 unresolved.";

#[derive(Default)]
pub(super) struct Options {
    source: String,
    pub design: DesignArgs,
    pub project: Value,
    pub manifest: Option<PathBuf>,
    pub target: PathBuf,
    pub relation: Option<String>,
    pub check: Option<String>,
    pub out: Option<PathBuf>,
    pub verify: Option<PathBuf>,
    pub tools: BTreeMap<String, PathBuf>,
    pub liberty: Vec<PathBuf>,
    pub corners: Vec<String>,
    pub export: bool,
    pub crossing: bool,
}

impl Options {
    pub fn parse(mut args: impl Iterator<Item = String>, crossing: bool) -> Result<Self> {
        let mut opt = Self {
            crossing,
            ..Self::default()
        };
        let mut explicit = false;
        while let Some(key) = args.next() {
            let mut next = || {
                args.next()
                    .ok_or_else(|| format!("E_INPUT: missing value for {key}"))
            };
            match key.as_str() {
                "--target" if opt.target.as_os_str().is_empty() => opt.target = next()?.into(),
                "--relation" if opt.relation.is_none() => opt.relation = Some(next()?),
                "--check-sdc" if opt.check.is_none() => opt.check = Some(next()?),
                "--out" if opt.out.is_none() => opt.out = Some(next()?.into()),
                "--verify-report" if opt.verify.is_none() => opt.verify = Some(next()?.into()),
                "--liberty" => opt.liberty.push(next()?.into()),
                "--corner" => opt.corners.push(id(&next()?)?.to_owned()),
                "--export-only" if !opt.export => opt.export = true,
                "--sta" | "--yosys" | "--abc" => {
                    let path = next()?;
                    let absolute =
                        fs::canonicalize(&path).map_err(|e| format!("E_TOOL: {path}: {e}"))?;
                    ensure!(
                        opt.tools.insert(key[2..].into(), absolute).is_none(),
                        "E_INPUT: duplicate {key}"
                    );
                }
                "--extension" | "--extension-lock" => {
                    return Err(format!("E_INPUT: unexpected {key}"))
                }
                _ if !key.starts_with('-') && opt.source.is_empty() => opt.source = key,
                _ if opt.design.option(&key, next)? => explicit = true,
                _ => return Err(format!("E_INPUT: unexpected or duplicate {key}")),
            }
        }
        ensure!(
            opt.out.is_some() != opt.verify.is_some() && (!crossing || opt.relation.is_some()),
            "E_INPUT: {HELP}"
        );
        if opt.export {
            ensure!(
                opt.tools.is_empty()
                    && opt.liberty.is_empty()
                    && opt.corners.is_empty()
                    && opt.relation.is_none(),
                "E_INPUT: --export-only requires a single primary clock and no STA inputs"
            );
        } else {
            ensure!(
                opt.tools.len() == 3 && !opt.liberty.is_empty(),
                "E_INPUT: explicit --yosys, --abc, --sta and --liberty required"
            );
        }
        if opt.source.ends_with(".toml") {
            ensure!(
                !explicit,
                "E_INPUT: set libraries, timing and parameters in the project"
            );
            opt.resolve_project()?;
        }
        ensure!(
            opt.source.ends_with(".xum") && !opt.target.as_os_str().is_empty(),
            "E_INPUT: {HELP}"
        );
        Ok(opt)
    }

    fn resolve_project(&mut self) -> Result<()> {
        let manifest = Path::new(&self.source);
        let data = toml_file(manifest)?;
        if data.get("target").is_some() {
            ensure!(
                self.target.as_os_str().is_empty(),
                "E_TARGET: project already selects a target"
            );
            self.target = manifest.to_owned();
        }
        self.manifest = Some(manifest.to_owned());
        self.project = crate::commands::project::inputs(manifest, false)?;
        let design = &self.project["design"];
        if design["dependencies"] == true || Path::new(string(&design["lockfile"])?).exists() {
            self.project = crate::commands::project::inputs(manifest, true)?;
        }
        let design = &self.project["design"];
        for (flag, key) in [
            ("--lib", "libs"),
            ("--timing", "timing"),
            ("--library-root", "library_roots"),
        ] {
            for file in array(&design[key])? {
                self.design.option(flag, || Ok(string(file)?.into()))?;
            }
        }
        for (flag, key) in [
            ("--library", "libraries"),
            ("--image", "images"),
            ("-P", "params"),
        ] {
            for (name, value) in object(&design[key])? {
                let arg = if flag == "-P" {
                    value.to_string()
                } else {
                    string(value)?.to_owned()
                };
                self.design.option(flag, || Ok(format!("{name}={arg}")))?;
            }
        }
        self.source = string(&design["top"])?.into();
        Ok(())
    }

    pub fn compile(&self, work: &Path) -> Result<(Value, Value)> {
        let d = &self.design;
        let files = Files {
            top: self.source.clone(),
            libs: d.libs.clone(),
            libraries: d.libraries.clone(),
            library_roots: d.library_roots.clone(),
            timing: d.timing.clone(),
            images: d.images.clone(),
            extensions: None,
            output: None,
        };
        let (build, _) = files.build(
            &mut xumi::project::Project::default(),
            &d.params,
            std::iter::empty(),
        )?;
        for notice in build.notices() {
            eprintln!("{notice}");
        }
        let artifact = |kind| {
            Files::artifact(false, &build, kind, true, false).map_err(|e| files.diagnostic(e))
        };
        let generated = build
            .netmap_with_outputs(true, &["rtlil"])
            .map_err(|e| files.diagnostic(e))?;
        let meta = generated.map();
        let graph = artifact("ir")?;
        let timing = artifact("timing")?;
        ensure!(
            meta["timing"] == timing,
            "E_STALE_MAP: inconsistent timing snapshot"
        );
        if let Some(manifest) = &self.manifest {
            ensure!(
                self.project["design"]["module"] == meta["top"],
                "E_TOP: expected project module {}",
                self.project["design"]["module"]
            );
            crate::commands::project::check_boundaries(manifest, &graph)?;
        }
        for (name, data) in [("netmap", meta), ("ir", &graph), ("timing", &timing)] {
            fs::write(work.join(format!("design.{name}")), data.to_string()).map_err(io)?;
        }
        let rtlil = &generated.texts()["rtlil"];
        let path = work.join("design.rtlil");
        fs::write(&path, rtlil).map_err(io)?;

        // Verify what the external tool will read, using the same checked
        // snapshot and exact bytes that produced its map.
        let map = work.join("design.netmap");
        let map = map.to_string_lossy();
        let saved = xumi::SavedMap::parse(&crate::read_source(&map)?)
            .map_err(|e| format!("{map}: E_STALE_MAP: invalid JSON: {e}"))?;
        ensure!(
            saved.direct(),
            "{map}: E_STALE_MAP: direct netlists require --emit netmap"
        );
        generated.verify(saved).map_err(|e| files.diagnostic(e))?;
        crate::verify_rtl("rtlil", &path.to_string_lossy(), rtlil.as_bytes())?;
        Ok((generated.into_parts().0, graph))
    }
}

#[derive(Deserialize)]
pub(super) struct Profile {
    pub device: Device,
    pub primitive: Register,
    pub toolchain: Tools,
}
#[derive(Deserialize)]
pub(super) struct Device {
    pub corners: Vec<String>,
    pub map_corner: String,
    time_unit: String,
    capacitance_unit: String,
    #[serde(default)]
    pub classify_inactive_ports: bool,
    #[serde(default)]
    pub models: BTreeMap<String, Model>,
}
#[derive(Deserialize)]
pub(super) struct Model {
    pub library: String,
    pub sha256: String,
}
#[derive(Deserialize)]
pub(super) struct Gate {
    pub cell: String,
    pub input: String,
    pub output: String,
}
#[derive(Deserialize)]
pub(super) struct Clear {
    pub cell: String,
    pub reset: String,
    pub data: String,
    pub output: String,
}
#[derive(Deserialize)]
pub(super) struct Register {
    pub cell: String,
    pub data: String,
    pub clock: String,
    pub output: String,
    pub inactive: BTreeMap<String, String>,
    pub inverter: Option<Gate>,
    pub buffer: Option<Gate>,
    #[serde(default)]
    pub high_clear: Vec<Clear>,
    #[serde(default)]
    pub low_clear: Vec<Clear>,
}
#[derive(Deserialize)]
pub(super) struct Tools {
    pub sta_version: String,
    source_edges: Vec<String>,
    pub input_transition_ns: String,
    pub output_load_pf: String,
}

fn toml_file(path: &Path) -> Result<Value> {
    toml::from_str(
        &fs::read_to_string(path).map_err(|e| format!("E_INPUT: {}: {e}", path.display()))?,
    )
    .map_err(|e| format!("E_INPUT: {}: {e}", path.display()))
}

pub(super) fn profile(opt: &Options, inputs: &mut Pins) -> Result<(Profile, Value)> {
    let mut config = json!({});
    let manifest = opt.target.canonicalize().map_err(io)?;
    let root = manifest
        .parent()
        .ok_or("E_TARGET: expected a target manifest")?;
    let target = inputs.toml(&manifest)?;
    let selection =
        serde_json::from_value(target["target"].clone()).map_err(|e| format!("E_TARGET: {e}"))?;
    let lock = crate::commands::project::target_lock(&manifest, &selection)
        .map_err(|e| format!("E_TARGET: {e}"))?;
    if !opt.project["lock"]["target"].is_null() {
        ensure!(
            opt.project["lock"]["target"] == lock,
            "E_TARGET: different project target"
        );
    }
    for package in object(&lock["packages"])?.values() {
        ensure!(
            opt.manifest.is_some() || array(&package["libs"])?.is_empty(),
            "E_TARGET: use a project to select target libraries"
        );
        for record in std::iter::once(package).chain(object(&package["files"])?.values()) {
            inputs.0.insert(
                root.join(string(&record["path"])?),
                string(&record["sha256"])?.to_owned(),
            );
        }
    }
    for (role, key) in object(&lock["selected"])? {
        config[role] = lock["packages"][string(key)?]["config"].clone();
    }
    let p: Profile = serde_json::from_value(config).map_err(|e| format!("E_TARGET: {e}"))?;
    let d = &p.device;
    ensure!(
        d.time_unit == "ns"
            && d.capacitance_unit == "pF"
            && d.corners.contains(&d.map_corner)
            && d.corners.iter().collect::<BTreeSet<_>>().len() == d.corners.len()
            && p.toolchain.source_edges == ["rising"]
            && p.toolchain.sta_version == "2.0.17",
        "E_TARGET: expected ns, pF, rising, OpenSTA 2.0.17 and distinct corners"
    );
    let r = &p.primitive;
    for name in [&r.cell, &r.data, &r.clock, &r.output]
        .into_iter()
        .chain(r.inactive.keys())
    {
        id(name)?;
    }
    ensure!(
        r.inactive.values().all(|v| v == "1" || v == "0"),
        "E_TARGET: expected binary control levels"
    );
    for gate in [&r.inverter, &r.buffer].into_iter().flatten() {
        id(&gate.cell)?;
        id(&gate.input)?;
        id(&gate.output)?;
    }
    ensure!(
        r.clock != r.data
            && r.clock != r.output
            && r.output != r.data
            && ![&r.data, &r.output, &r.clock]
                .iter()
                .any(|key| r.inactive.contains_key(*key)),
        "E_TARGET: register pins must be distinct"
    );
    for value in [
        &p.toolchain.input_transition_ns,
        &p.toolchain.output_load_pf,
    ] {
        ensure!(
            fs_value(value)? >= 0,
            "E_TARGET: negative transition or load {value}"
        );
    }
    let mut libraries = BTreeSet::new();
    for c in &d.corners {
        id(c)?;
        if !opt.export {
            let model = d.models.get(c).ok_or_else(|| {
                format!("E_MODEL: target must declare config.models.{c} with library and sha256")
            })?;
            ensure!(
                libraries.insert(id(&model.library)?),
                "E_MODEL: duplicate Liberty {}",
                model.library
            );
        }
    }
    Ok((p, lock))
}

pub(super) fn models(
    opt: &Options,
    device: &Device,
    inputs: &mut Pins,
) -> Result<BTreeMap<String, Vec<u8>>> {
    let mut files = opt.liberty.clone();
    let mut result = BTreeMap::new();
    let directory = files.len() == 1 && files[0].is_dir();
    let mut seen = BTreeSet::new();
    for corner in &opt.corners {
        ensure!(
            device.corners.contains(corner) && seen.insert(corner),
            "E_CORNER: unknown or duplicate {corner}"
        );
    }
    seen.insert(&device.map_corner);
    for corner in seen {
        let model = &device.models[corner];
        let filename = format!("{}.lib", model.library);
        let file = if directory {
            files[0].join(&filename)
        } else {
            let idx = files
                .iter()
                .position(|f| f.file_name().and_then(|n| n.to_str()) == Some(&filename))
                .ok_or_else(|| format!("E_MODEL: missing {filename}"))?;
            files.remove(idx)
        };
        let bytes = inputs.read(&file)?;
        ensure!(
            inputs.0[&file] == model.sha256,
            "E_CORNER: {}: wrong model revision or corner",
            file.display()
        );
        let text = std::str::from_utf8(&bytes).map_err(|e| format!("E_MODEL: {e}"))?;
        let header = text
            .lines()
            .map(|s| s.split_whitespace().collect::<String>())
            .take_while(|s| !s.starts_with("cell("))
            .collect::<Vec<_>>();
        for key in [
            format!("library({}){{", model.library),
            "time_unit:\"1ns\";".into(),
            "capacitive_load_unit(1,pf);".into(),
        ] {
            ensure!(header.contains(&key), "E_MODEL: {filename}: expected {key}");
        }
        result.insert(corner.clone(), bytes);
    }
    ensure!(
        directory || files.is_empty(),
        "E_MODEL: unused or duplicate Liberty files {files:?}"
    );
    Ok(result)
}

pub(super) fn digest(bytes: impl AsRef<[u8]>) -> String {
    Sha256::digest(bytes)
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect()
}

#[derive(Default)]
pub(super) struct Pins(pub BTreeMap<PathBuf, String>);
impl Pins {
    pub fn read(&mut self, path: &Path) -> Result<Vec<u8>> {
        let bytes = fs::read(path).map_err(|e| format!("E_INPUT: {}: {e}", path.display()))?;
        self.0.insert(path.to_owned(), digest(&bytes));
        Ok(bytes)
    }
    pub fn toml(&mut self, path: &Path) -> Result<Value> {
        let data = self.read(path)?;
        toml::from_str(std::str::from_utf8(&data).map_err(|e| format!("E_INPUT: {e}"))?)
            .map_err(|e| format!("E_INPUT: {}: {e}", path.display()))
    }
    pub fn verify(&self) -> Result<()> {
        for (path, expected) in &self.0 {
            ensure!(
                digest(fs::read(path).map_err(io)?) == *expected,
                "E_CHANGED: {} changed during analysis",
                path.display()
            );
        }
        Ok(())
    }
}
