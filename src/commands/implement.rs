//! Native physical delivery: no subprocess, script, or external intermediate.
use super::{digest, project};
use crate::extensions::output::{output_error, Staging};
use crate::{DesignArgs, Files};
use serde::Deserialize;
use serde_json::{json, Value};
use std::collections::BTreeMap;
use std::fs;
use std::path::{Path, PathBuf};
use std::process::ExitCode;
use xumi::fabric::{encode::encode, pnr::place_route, synth::synthesize, Device, Graph, PinMap};
use xumi::project::Build;

const HELP: &str =
    "Usage: xumi implement TOP.xum [design options] | MANIFEST.toml [--config NAME] [--locked]
       --device-data DIR --pins PINS.json [--seed N] --out NEW_DIR
Read device.json and switches.bin from DIR. The pin file names the part, package
and every port bit's pad. No external tool or package command is executed.
Writes image.bit, circuit.json, layout.json and report.json together.
A generated image is not timing sign-off, independent readback or board validation.";

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Constraints {
    part: String,
    package: String,
    #[serde(deserialize_with = "xumi::fabric::unique_pins")]
    pins: PinMap,
}

struct Request {
    top: String,
    config: Option<String>,
    locked: bool,
    design: DesignArgs,
    data: PathBuf,
    pins: PathBuf,
    out: PathBuf,
    seed: u64,
}

impl Request {
    fn parse(mut args: impl Iterator<Item = String>) -> Result<Self, String> {
        let mut design = DesignArgs::default();
        let (mut top, mut config, mut data, mut pins, mut out, mut seed) =
            (None, None, None, None, None, None);
        let mut locked = false;
        while let Some(arg) = args.next() {
            let mut take = || {
                args.next()
                    .ok_or_else(|| format!("E_IMPLEMENT: missing value after {arg}"))
            };
            match arg.as_str() {
                "--config" if config.is_none() => config = Some(take()?),
                "--locked" if !locked => locked = true,
                "--device-data" if data.is_none() => data = Some(PathBuf::from(take()?)),
                "--pins" if pins.is_none() => pins = Some(PathBuf::from(take()?)),
                "--seed" if seed.is_none() => {
                    seed = Some(
                        take()?
                            .parse()
                            .map_err(|_| "E_IMPLEMENT: expected an unsigned seed")?,
                    )
                }
                "--out" if out.is_none() => out = Some(PathBuf::from(take()?)),
                _ if !arg.starts_with('-') && top.is_none() => top = Some(arg),
                _ if design.option(&arg, take)? => (),
                _ => return Err(format!("E_IMPLEMENT: unexpected {arg}\n{HELP}")),
            }
        }
        let (Some(top), Some(data), Some(pins), Some(out)) = (top, data, pins, out) else {
            return Err(format!(
                "E_IMPLEMENT: missing design, data, pins or destination\n{HELP}"
            ));
        };
        if out.file_name().is_none() || out.symlink_metadata().is_ok() {
            return Err(format!(
                "E_OUTPUT: expected a new named directory: {}",
                out.display()
            ));
        }
        Ok(Self {
            top,
            design,
            config,
            locked,
            data,
            pins,
            out,
            seed: seed.unwrap_or(1),
        })
    }

    fn snapshot(&self) -> Result<(Files, Build, Value), String> {
        let first = self
            .out
            .ancestors()
            .take_while(|p| !p.as_os_str().is_empty() && !p.exists())
            .last()
            .unwrap_or(&self.out);
        let dest = first.to_str().ok_or("E_OUTPUT: invalid directory")?;
        let design = &self.design;
        if !self.top.ends_with(".toml") {
            if self.config.is_some() || self.locked {
                return Err("E_IMPLEMENT: --config and --locked require a project".into());
            }
            let (files, build) =
                design
                    .clone()
                    .snapshot_outputs(self.top.clone(), Some(dest), None)?;
            return Ok((files, build, Value::Null));
        }
        if !design.params.is_empty()
            || !design.library_roots.is_empty()
            || !design.libraries.is_empty()
            || !design.libs.is_empty()
            || !design.timing.is_empty()
            || !design.images.is_empty()
            || design.lock_file.is_some()
        {
            return Err("E_IMPLEMENT: declare design inputs in the project".into());
        }
        let dirs: Vec<_> = design.package_dirs.iter().map(PathBuf::from).collect();
        let (files, build, plan) = project::snapshot(
            Path::new(&self.top),
            self.config.as_deref(),
            &dirs,
            self.locked,
            None,
        )?;
        project::protect_output(&plan, dest).map_err(|e| format!("E_OUTPUT: {e}"))?;
        Ok((files, build, plan))
    }

    fn load(&self, plan: &Value) -> Result<(Device, Graph, PinMap, Value), String> {
        let read = |path: &Path| fs::read(path).map_err(|e| format!("{}: {e}", path.display()));
        let constraints: Constraints = serde_json::from_slice(&read(&self.pins)?)
            .map_err(|e| format!("{}: {e}", self.pins.display()))?;
        let metadata = read(&self.data.join("device.json"))?;
        let switches = read(&self.data.join("switches.bin"))?;
        let (device, graph) = Device::read(&metadata, &switches)?;
        if constraints.part != device.part || constraints.package != device.package {
            return Err(format!(
                "target part/package mismatch: pins require {}-{}, data describes {}-{}",
                constraints.part, constraints.package, device.part, device.package
            ));
        }
        let metadata_id = digest(&metadata);
        let target = &plan["lock"]["target"];
        if let Some(name) = target["selected"]["device"].as_str() {
            let config = &target["packages"][name]["config"];
            for (key, actual) in [
                ("part", &device.part),
                ("package", &device.package),
                ("fabric_sha256", &metadata_id),
            ] {
                if let Some(expected) = config.get(key) {
                    if expected.as_str() != Some(actual.as_str()) {
                        return Err(format!(
                            "project target {name}.{key}: expected {expected}, got {actual}"
                        ));
                    }
                }
            }
        }
        let identity = json!({"device.json":metadata_id,"switches.bin":device.switches_sha256});
        Ok((device, graph, constraints.pins, identity))
    }
}

pub(super) fn run(args: impl Iterator<Item = String>) -> Result<ExitCode, String> {
    let mut args = args.peekable();
    if matches!(args.peek().map(String::as_str), Some("--help" | "-h")) {
        println!("{HELP}");
        return Ok(ExitCode::SUCCESS);
    }
    let req = Request::parse(args)?;
    let (files, build, project) = req.snapshot()?;
    for notice in build.notices() {
        eprintln!("{notice}");
    }
    let design = build.simulation_design().map_err(|e| files.diagnostic(e))?;
    let (device, graph, pins, data) = req
        .load(&project)
        .map_err(|e| format!("E_DEVICE_DATA: {e}"))?;
    let circuit =
        synthesize(&design, &device).map_err(|e| format!("E_IMPLEMENT: synthesis: {e}"))?;
    let layout = place_route(&circuit, &device, &graph, &pins, req.seed)
        .map_err(|e| format!("E_IMPLEMENT: placement/routing: {e}"))?;
    let bits = device
        .configure(&graph, &circuit, &pins, &layout)
        .map_err(|e| format!("E_IMPLEMENT: configuration: {e}"))?;
    let analysis = xumi::fabric::timing::analyze(&device, &graph, &circuit, &layout, &build.timing)
        .map_err(|e| format!("E_IMPLEMENT: routed timing: {e}"))?;
    let image =
        encode(&bits, &device.recipe).map_err(|e| format!("E_DEVICE_DATA: encoding: {e}"))?;
    let mut resources = BTreeMap::new();
    for cell in &circuit.cells {
        *resources.entry(&cell.kind).or_insert(0usize) += 1;
    }
    let mut unknown = 0usize;
    let mut switches = 0usize;
    for &(wire, index) in layout.routes.values().flatten() {
        switches += 1;
        if graph.edges[wire as usize][index].delay_ps == 0 {
            unknown += 1;
        }
    }
    let json_error = |e| format!("E_OUTPUT: {e}");
    let circuit_bytes = serde_json::to_vec(&circuit).map_err(json_error)?;
    let layout_bytes = serde_json::to_vec(&layout).map_err(json_error)?;
    let mut report = json!({
        "schema":1,"status":"ok","implementation":"native","top":build.top,
        "part":device.part,"package":device.package,"revision":device.revision,
        "data_sha256":data,"seed":req.seed,"pins":pins,"resources":resources,
        "project":project["identity"],"config":req.config,"constraints":build.timing_json(),
        "sources":build.source_files().map(|(p,s)|(p,digest(s))).collect::<BTreeMap<_,_>>(),
        "images":build.images().iter().map(|(p,s)|(p,digest(s))).collect::<BTreeMap<_,_>>(),
        "timing_files":build.timing_files().iter().map(|(p,s)|(p,digest(s))).collect::<BTreeMap<_,_>>(),
        "switches":switches,"unknown_switch_delays":unknown,
        "image_bytes":image.len(),"image_sha256":digest(&image),
        "circuit_sha256":digest(&circuit_bytes),"layout_sha256":digest(&layout_bytes),
        "timing":"not_verified","board":"not_run","independent_readback":"not_run"
    });
    report["timing_analysis"] = analysis;
    let receipt = serde_json::to_string(&report).map_err(json_error)?;
    let stage = Staging::new(&req.out)?;
    for (name, bytes) in [
        ("image.bit", image.as_slice()),
        ("layout.json", &layout_bytes),
        ("circuit.json", &circuit_bytes),
        ("report.json", receipt.as_bytes()),
    ] {
        fs::write(stage.products.join(name), bytes).map_err(output_error)?;
    }
    stage.publish()?;
    println!("{receipt}");
    Ok(ExitCode::SUCCESS)
}
