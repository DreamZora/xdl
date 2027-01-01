//! A paired run, not a comparison of unrelated or user-edited reports.
//! The target describes cells and placement; a separate, caller-selected
//! toolchain grants permission to run the external programs.
mod flow;
mod readback;
mod replay;
mod report;

use super::{source, HELP};
use num_traits::ToPrimitive;
use serde::Deserialize;
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};
use std::fs;
use std::path::{Path, PathBuf};
use std::process::ExitCode;
use xumi::project::Build;

fn text(path: &Path) -> Result<String, String> {
    fs::read_to_string(path).map_err(|e| format!("{}: {e}", path.display()))
}

fn config<T: serde::de::DeserializeOwned>(path: &Path) -> Result<T, String> {
    toml::from_str(&text(path)?).map_err(|e| format!("{}: {e}", path.display()))
}

fn put(path: &Path, bytes: impl AsRef<[u8]>) -> Result<(), String> {
    fs::write(path, bytes).map_err(|e| format!("{}: {e}", path.display()))
}

fn directory(path: &Path) -> Result<(), String> {
    fs::create_dir(path)
        .map_err(|e| format!("expected a new output directory {}: {e}", path.display()))
}

fn identifier(name: &str) -> bool {
    name.starts_with(|c: char| c.is_ascii_alphabetic() || c == '_')
        && name.bytes().all(|c| c.is_ascii_alphanumeric() || c == b'_')
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Target {
    format: String,
    package: PathBuf,
    part: String,
    pins: PathBuf,
    vectors: PathBuf,
    seeds: Vec<u32>,
    netlist: String,
    max_increase: BTreeMap<String, i64>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Package {
    name: String,
    synth: String,
    family: String,
    define: String,
    packages: BTreeMap<String, String>,
    tiles: PathBuf,
    origin: PathBuf,
    io_suffix: String,
    clock_suffix: String,
    logic: String,
    cells: BTreeMap<String, Vec<String>>,
}

struct Inputs {
    target: Target,
    package: Package,
    vectors: String,
    pcf: String,
    pins: BTreeMap<String, String>,
    tiles: readback::Layout,
    origin: source::Layout,
    tools: flow::Tools,
}

impl Inputs {
    fn load(file: &Path, toolchain: &Path) -> Result<Self, String> {
        let target: Target = config(file)?;
        let base = file.parent().unwrap_or(Path::new(""));
        let package_file = base.join(&target.package);
        let package: Package = config(&package_file)?;
        if target.format != "xumi-physical-v1"
            || !matches!(target.netlist.as_str(), "rtlil" | "gates")
            || !package.packages.contains_key(&target.part)
            || !identifier(&target.part)
            || !target.part.contains(|c: char| c.is_ascii_digit())
            || !package.synth.starts_with("synth_")
            || ![&package.synth, &package.family, &package.define]
                .iter()
                .all(|s| identifier(s))
        {
            return Err("invalid target, netlist or synthesis configuration".into());
        }
        if target.seeds.is_empty()
            || target.seeds.iter().collect::<BTreeSet<_>>().len() != target.seeds.len()
        {
            return Err("expected a nonempty set of unique seeds".into());
        }
        let mut cells = BTreeSet::new();
        if package
            .cells
            .keys()
            .map(String::as_str)
            .ne(["dsp", "ff", "lut", "other", "ram"])
            || !package
                .cells
                .values()
                .flatten()
                .all(|name| cells.insert(name))
        {
            return Err("expected disjoint lut, ff, ram, dsp and other cell lists".into());
        }
        for (key, value) in &target.max_increase {
            if !matches!(
                key.as_str(),
                "lut" | "ff" | "ram" | "dsp" | "logic" | "delay_ps"
            ) || *value < 0
            {
                return Err(format!("invalid max_increase.{key} = {value}"));
            }
        }
        let pcf = text(&base.join(&target.pins))?;
        let mut pins = BTreeMap::new();
        let mut pads = BTreeSet::new();
        for line in pcf.lines() {
            let fields: Vec<_> = line.split('#').next().unwrap().split_whitespace().collect();
            match fields.as_slice() {
                [] => (),
                ["set_io", port, pad]
                    if pads.insert(*pad)
                        && pins.insert(port.to_string(), pad.to_string()).is_none() => {}
                _ => return Err(format!("invalid or duplicate pin constraint: {line}")),
            }
        }
        let vectors = text(&base.join(&target.vectors))?;
        if pins.is_empty() || vectors.trim().is_empty() {
            return Err("expected pins and independent vectors".into());
        }
        let root = package_file.parent().unwrap_or(Path::new(""));
        let tiles = config(&root.join(&package.tiles))?;
        let origin = config(&root.join(&package.origin))?;
        let tools = flow::Tools::load(toolchain)?;
        Ok(Self {
            target,
            package,
            vectors,
            pcf,
            pins,
            tiles,
            origin,
            tools,
        })
    }

    fn identity(&self) -> Value {
        let t = &self.target;
        json!({"package": self.package.name, "part": t.part, "footprint":self.package.packages[&t.part],
          "seeds":t.seeds,"pins":self.pins,"netlist":t.netlist,"tools":self.tools.paths,
          "max_increase":t.max_increase})
    }
}

struct Clock {
    name: String,
    period_ps: i64,
}

fn clock(build: &Build) -> Result<Clock, String> {
    let timing = build.timing_json();
    let ir = &build.timing;
    if ir.clocks.len() != 1
        || timing["unconstrained_clocks"] != json!([])
        || timing["unconstrained_io"] != json!([])
        || ir.io.values().any(|b| !b.rising)
    {
        return Err(
            "E_PHYSICAL_TIMING: expected one clock and complete rising-edge I/O budgets".into(),
        );
    }
    let (name, c) = ir.clocks.first_key_value().unwrap();
    let period = c.waveform.period.seconds() * num_bigint::BigInt::from(1_000_000_000_000_u64);
    if !c.default_waveform || !period.is_integer() {
        return Err("E_PHYSICAL_TIMING: expected default waveform and whole picoseconds".into());
    }
    let period_ps = period
        .to_integer()
        .to_i64()
        .ok_or("E_PHYSICAL_TIMING: period too large")?;
    Ok(Clock {
        name: name.clone(),
        period_ps,
    })
}

fn constraints(old: &Build, new: &Build) -> Result<Clock, String> {
    let a = clock(old)?;
    let b = clock(new)?;
    if a.name != b.name
        || a.period_ps != b.period_ps
        || old.timing.io.len() != new.timing.io.len()
        || old.timing.io.iter().any(|(name, l)| {
            new.timing.io.get(name).is_none_or(|r| {
                l.input != r.input
                    || l.width != r.width
                    || l.clock != r.clock
                    || l.min != r.min
                    || l.max != r.max
                    || l.reset.as_ref().map(|v| v.active_high)
                        != r.reset.as_ref().map(|v| v.active_high)
            })
        })
    {
        return Err("E_PHYSICAL_TIMING: different clock or I/O constraints".into());
    }
    Ok(a)
}

#[derive(Default)]
pub(crate) struct DiffOptions {
    target: Option<PathBuf>,
    tools: Option<PathBuf>,
    output: Option<PathBuf>,
}

impl DiffOptions {
    pub(crate) fn option(
        &mut self,
        arg: &str,
        mut take: impl FnMut() -> Result<String, String>,
    ) -> Result<bool, String> {
        let option = match arg {
            "--target" => &mut self.target,
            "--toolchain" => &mut self.tools,
            "--physical-out" => &mut self.output,
            _ => return Ok(false),
        };
        if option.replace(PathBuf::from(take()?)).is_some() {
            return Err(format!("duplicate {arg}"));
        }
        Ok(true)
    }

    pub(crate) fn compare(
        &self,
        old: &Build,
        new: &Build,
        report: &mut Value,
    ) -> Result<(), String> {
        let (target, tools, output) = match (&self.target, &self.tools, &self.output) {
            (None, None, None) => return Ok(()),
            (Some(a), Some(b), Some(c)) => (a, b, c),
            _ => return Err(HELP.into()),
        };
        let clock = constraints(old, new)?;
        let inputs = Inputs::load(target, tools).map_err(|e| format!("E_PHYSICAL_CONFIG: {e}"))?;
        let bench = replay::Bench::new(&inputs, old, new, &clock)?;
        directory(output)?;
        let versions = inputs.tools.versions(output)?;
        let implement = |name: &str, build: &Build| -> Result<Value, String> {
            let work = output.join(name);
            directory(&work)?;
            flow::implement(&inputs, build, &clock, &bench, &work)
                .map_err(|e| format!("{name}: {e}"))
        };
        let runs = [implement("old", old)?, implement("new", new)?];
        inputs.tools.verify()?;
        let result = report::compare(&inputs, &clock, &runs, versions)?;
        put(
            &output.join("comparison.json"),
            serde_json::to_vec_pretty(&result).unwrap(),
        )?;
        report["physical"] = result;
        Ok(())
    }
}

pub(crate) fn status(report: &Value) -> ExitCode {
    if report["physical"]["budget"]["passed"] == false {
        ExitCode::FAILURE
    } else {
        ExitCode::SUCCESS
    }
}

pub(crate) fn render(physical: &Value) -> String {
    report::render(physical)
}

pub(super) fn check(target: &Path, tools: &Path) -> Result<Value, String> {
    Inputs::load(target, tools)
        .map(|inputs| inputs.identity())
        .map_err(|e| format!("E_PHYSICAL_CONFIG: {e}"))
}

/// Check the two ASC views before publishing a netlist. The task still
/// needs a separate replay against the caller's independent expectations.
pub(super) fn restore(
    layout: &str,
    routed: &str,
    original: &str,
    decoded: &str,
    out: &str,
) -> Result<Value, String> {
    let tiles = config(Path::new(layout)).map_err(|e| format!("E_PHYSICAL_CONFIG: {e}"))?;
    let mut design = xumi::strict_json(&crate::read_source(routed)?)
        .map_err(|e| format!("E_PHYSICAL_BITS: {routed}: {e}"))?;
    let settings = &design["modules"]["top"]["settings"];
    if settings["arch.package"].as_str().is_none_or(str::is_empty)
        || ["place", "route"].iter().any(|k| {
            settings[k]
                .as_str()
                .and_then(|s| u32::from_str_radix(s, 2).ok())
                != Some(1)
        })
    {
        return Err(
            "E_PHYSICAL_IDENTITY: expected placed and routed netlist with a package".into(),
        );
    }
    let identity = |file: &str| crate::file_id(file).map_err(|e| format!("E_INPUT: {file}: {e}"));
    if identity(original)? == identity(decoded)? {
        return Err("E_PHYSICAL_BITS: expected separate source and decoded ASC files".into());
    }
    let mut report = readback::restore(
        &tiles,
        &crate::read_source(original)?,
        &crate::read_source(decoded)?,
        &mut design,
    )
    .map_err(|e| format!("E_PHYSICAL_BITS: {e}"))?;
    if report["logic_cells"] == 0 && report["ram_blocks"] == 0 {
        return Err("E_PHYSICAL_BITS: no logic or RAM settings to restore".into());
    }
    report["independent_routing"] = json!(false);
    report["functional_replay"] = json!("not_run");
    report["board"] = json!("not_run");
    crate::publish_new([(out, design.to_string().as_str())])?;
    Ok(report)
}

fn diagnostic(e: xumi::Error) -> String {
    format!(
        "{}:{}:{}: {}: {}",
        e.source.as_deref().unwrap_or("<design>"),
        e.at.line,
        e.at.column,
        e.code,
        e.message
    )
}
