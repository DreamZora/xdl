//! Place a registered combinational block. All primitive names, pins, modes,
//! limits, and device-specific grid labels come from the explicit profile.
mod graph;
mod timing;

use super::mapping::tools::{digest, file_digest, read};
use super::replay::netlist::{Cell, Module, Netlist};
use crate::extensions::{native_tool, output::Staging};
use serde::Deserialize;
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};
use std::fs;
use std::path::Path;
use std::process::{Command, ExitCode};
use std::time::Duration;

const HELP: &str = "Usage: xumi placement NET.json --target PROJECT.toml --profile PROFILE.toml
             --layout auto|cluster|dual --seed N --nextpnr FILE --out DIR [--timing TABLE]
Place a registered two-input block using a trusted nextpnr build. --out . requires
an empty working directory. Exit 1 preserves a measured setup violation; exit 2
means the inputs or evidence failed validation.";

type Parameters = BTreeMap<String, u64>;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Profile {
    format: String,
    legacy_format: String,
    site: String,
    device: String,
    package: String,
    timing_sha256: String,
    signed_max_mhz: u32,
    operand_width: usize,
    result_width: usize,
    mapped_width: usize,
    mapped_result: usize,
    cell: String,
    packed_cell: String,
    inputs: [String; 2],
    output: String,
    signed: [String; 2],
    separator: String,
    first_outputs: [Vec<usize>; 2],
    placement: String,
    packed_placement: String,
    register: Register,
    packed_register: Register,
    io: Io,
    parameters: Parameters,
    modes: BTreeMap<String, Mode>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Mode {
    active_width: usize,
    blocks: [String; 2],
    path_counts: [usize; 2],
    #[serde(default)]
    parameters: BTreeMap<String, String>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Register {
    cell: String,
    input: String,
    output: String,
    clock: String,
    reset: String,
    #[serde(default)]
    parameters: Parameters,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Io {
    cell: String,
    pad: String,
    input: String,
    output: String,
    mode: String,
    input_mode: u64,
    output_mode: u64,
    buffer: String,
    buffer_in: String,
    buffer_out: String,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Project {
    format: String,
    period_ps: u32,
    top: Option<String>,
    clock: Option<String>,
    reset: Option<String>,
    operands: Option<[String; 2]>,
    result: Option<String>,
    device: Option<String>,
    package: Option<String>,
    timing_sha256: Option<String>,
    placement: Option<Sites>,
}

#[derive(Deserialize)]
#[serde(untagged, deny_unknown_fields)]
enum Sites {
    Explicit {
        dsp: String,
        inputs: Vec<String>,
        outputs: Vec<String>,
    },
    Grid {
        dsp: String,
        columns: Vec<u32>,
        rows: Vec<u32>,
        sites: Vec<u32>,
    },
}

impl Project {
    fn locations(&self, p: &Profile, layout: &str) -> Result<Vec<String>, String> {
        if self.format == "inferred-placement-v1" {
            if self.period_ps == 0
                || self.top.is_some()
                || self.clock.is_some()
                || self.reset.is_some()
                || self.operands.is_some()
                || self.result.is_some()
                || self.placement.is_some()
                || self.device.is_some()
                || self.package.is_some()
                || self.timing_sha256.is_some()
                || layout != "auto"
            {
                return Err(
                    "automatic interface inference requires auto layout and just a period".into(),
                );
            }
            return Ok(Vec::new());
        }
        if self.top.is_none() {
            return Err("project must identify the top module".into());
        }
        let old = self.format == p.legacy_format;
        if self.period_ps == 0
            || (if old {
                self.device.as_ref() != Some(&p.device)
                    || self.package.as_ref() != Some(&p.package)
                    || self.timing_sha256.as_ref() != Some(&p.timing_sha256)
            } else {
                self.format != p.format
                    || self.device.is_some()
                    || self.package.is_some()
                    || self.timing_sha256.is_some()
            })
        {
            return Err("project format, device, period or timing database mismatch".into());
        }
        let inputs = 2 * p.operand_width;
        let mut labels = Vec::new();
        match &self.placement {
            None if layout == "auto" => return Ok(labels),
            Some(Sites::Explicit {
                dsp,
                inputs: a,
                outputs: b,
            }) if !old && a.len() == inputs && b.len() == p.result_width => {
                labels.extend(a.iter().chain(b).cloned());
                labels.push(dsp.clone());
            }
            Some(Sites::Grid {
                dsp,
                columns,
                rows,
                sites,
            }) if old && columns.len() * rows.len() * sites.len() == inputs + p.result_width => {
                for row in rows {
                    for slot in sites {
                        for col in columns {
                            labels.push(
                                p.site
                                    .replace("{row}", &row.to_string())
                                    .replace("{slot}", &slot.to_string())
                                    .replace("{col}", &col.to_string()),
                            );
                        }
                    }
                }
                labels.push(dsp.clone());
            }
            _ => return Err("expected a complete ordered register and block placement".into()),
        }
        if labels.iter().any(String::is_empty)
            || labels.iter().collect::<BTreeSet<_>>().len() != labels.len()
        {
            return Err("empty or overlapping sites".into());
        }
        if layout == "auto" {
            labels.clear();
        }
        Ok(labels)
    }
}

fn put(path: &Path, text: impl AsRef<[u8]>) -> Result<(), String> {
    fs::write(path, text).map_err(|e| format!("{}: {e}", path.display()))
}

fn toml<T: serde::de::DeserializeOwned>(bytes: &[u8]) -> Result<T, String> {
    toml::from_str(std::str::from_utf8(bytes).map_err(|e| e.to_string())?)
        .map_err(|e| e.to_string())
}

fn request(net: String, mut args: impl Iterator<Item = String>) -> Result<Value, String> {
    let mut opts = BTreeMap::new();
    while let Some(flag) = args.next() {
        let value = args
            .next()
            .ok_or_else(|| format!("missing value for {flag}"))?;
        if !matches!(
            flag.as_str(),
            "--profile" | "--target" | "--timing" | "--nextpnr" | "--seed" | "--layout" | "--out"
        ) || opts.insert(flag.clone(), value).is_some()
        {
            return Err(format!("unknown or duplicate argument {flag}"));
        }
    }
    let get = |k: &str| {
        opts.get(k)
            .map(String::as_str)
            .ok_or_else(|| format!("missing {k}"))
    };
    let router = native_tool(get("--nextpnr")?)?;
    let tool_stamp = file_digest(&router)?;
    let seed = get("--seed")?
        .parse::<u32>()
        .map_err(|_| "expected an unsigned seed")?;
    let layout = get("--layout")?;
    if !matches!(layout, "auto" | "cluster" | "dual") {
        return Err(format!("unknown layout {layout}"));
    }
    let net = read(Path::new(&net))?;
    let profile = read(Path::new(get("--profile")?))?;
    let project = read(Path::new(get("--target")?))?;
    let p: Profile = toml(&profile)?;
    let target: Project = toml(&project)?;
    let mode = p
        .modes
        .get(if layout == "dual" { "dual" } else { "full" })
        .ok_or("missing selected mode")?;
    if p.operand_width == 0
        || p.result_width == 0
        || p.operand_width > mode.active_width
        || mode.active_width > p.mapped_width
        || p.result_width > p.mapped_result
        || p.mapped_width > 65536
        || p.mapped_result > 65536
        || p.first_outputs
            .iter()
            .any(|v| v.len() != p.mapped_width || v.iter().any(|bit| *bit >= p.result_width))
        || p.signed_max_mhz == 0
        || ![&p.device, &p.package]
            .iter()
            .all(|v| !v.is_empty() && v.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'_'))
    {
        return Err("invalid package pin dimensions, clock limit or target".into());
    }
    let times = if let Some(path) = opts.get("--timing") {
        let bytes = read(Path::new(path))?;
        if bytes == b"nextpnr-sdf-v1\n" {
            None
        } else if digest(&bytes) == p.timing_sha256 {
            Some(String::from_utf8(bytes).map_err(|e| e.to_string())?)
        } else {
            return Err("timing database mismatch".into());
        }
    } else {
        None
    };
    let sites = target.locations(&p, layout)?;
    if target.format != "inferred-placement-v1" && times.is_none() {
        return Err("explicit projects require the pinned timing database (--timing)".into());
    }
    let design = Netlist::parse(&net)?;
    let mapped = graph::prepare(&p, mode, &target, &design, &sites, &net)?;
    let out = Path::new(get("--out")?);
    let stage = if out == Path::new(".") {
        if fs::read_dir(".")
            .map_err(|e| e.to_string())?
            .next()
            .is_some()
        {
            return Err("--out . requires an empty working directory".into());
        }
        None
    } else {
        Some(Staging::new(out)?)
    };
    let work = stage.as_ref().map_or(out, |s| &s.products);
    put(&work.join("net.json"), &mapped.bytes)?;
    let freq = 1e6 / f64::from(target.period_ps);
    let output = super::process::checked(
        Command::new(&router).current_dir(work).args([
            &format!("--{}", p.device),
            "--package",
            &p.package,
            "--seed",
            &seed.to_string(),
            "--freq",
            &freq.to_string(),
            "--json",
            "net.json",
            "--write",
            "routed.json",
            "--asc",
            "test.asc",
            "--report",
            "report.json",
            "--sdf",
            "timing.sdf",
            "--timing-allow-fail",
            "--detailed-timing-report",
        ]),
        Duration::from_secs(90),
    )?;
    put(
        &work.join("route.log"),
        [output.stdout, output.stderr].concat(),
    )?;
    if file_digest(&router)? != tool_stamp || read(&work.join("net.json"))? != mapped.bytes {
        return Err("tool or circuit changed during route".into());
    }
    let routed = read(&work.join("routed.json"))?;
    let route = Netlist::parse(&routed)?;
    let graph = graph::inspect(&p, mode, &mapped, &route, &sites)?;
    let raw: Value = serde_json::from_slice(&routed).map_err(|e| e.to_string())?;
    let settings = &raw["modules"]["top"]["settings"];
    let clock = settings["target_freq"]
        .as_str()
        .and_then(|x| x.parse::<f64>().ok());
    if settings["arch.type"] != p.device
        || settings["arch.package"] != p.package
        || settings["route"]
            .as_str()
            .and_then(|x| u32::from_str_radix(x, 2).ok())
            != Some(1)
        || !clock.is_some_and(|v| (v / freq / 1e6 - 1.0).abs() < 1e-6)
    {
        return Err("inconsistent device, route or target frequency".into());
    }
    let report: Value =
        serde_json::from_slice(&read(&work.join("report.json"))?).map_err(|e| e.to_string())?;
    let mut result = timing::audit(
        work,
        &p,
        &graph,
        &report,
        times.as_deref(),
        target.period_ps,
    )?;
    let mut products = BTreeMap::new();
    for name in [
        "net.json",
        "routed.json",
        "test.asc",
        "timing.sdf",
        "report.json",
        "paths.json",
    ] {
        let path = work.join(name);
        if !fs::symlink_metadata(&path).is_ok_and(|m| m.is_file() && m.len() > 0) {
            return Err(format!("missing product {name}"));
        }
        products.insert(name, file_digest(&path)?);
    }
    result["products"] = json!(products);
    result["seed"] = json!(seed);
    result["layout"] = json!(layout);
    result["input"] = json!(digest(&net));
    result["profile"] = json!(digest(&profile));
    result["target"] = json!(digest(&project));
    result["nextpnr"] = json!(tool_stamp);
    put(&work.join("setup.json"), format!("{result:#}\n"))?;
    if let Some(stage) = stage {
        stage.publish()?;
    }
    Ok(result)
}

pub(crate) fn run(mut args: impl Iterator<Item = String>) -> Result<ExitCode, String> {
    let first = args.next();
    if matches!(first.as_deref(), Some("--help" | "-h")) {
        println!("{HELP}");
        return Ok(ExitCode::SUCCESS);
    }
    match first
        .ok_or_else(|| HELP.to_string())
        .and_then(|net| request(net, args))
    {
        Ok(row) => {
            let failed = row["status"] != "met";
            if failed {
                eprintln!(
                    "E_SETUP: {} ps slack at {} -> {}",
                    row["slack_ps"], row["critical"]["launch"], row["critical"]["capture"]
                );
            }
            println!("{row:#}");
            Ok(ExitCode::from(u8::from(failed)))
        }
        Err(e) => {
            eprintln!("E_PLACEMENT: {e}");
            Ok(ExitCode::from(2))
        }
    }
}
