//! Native constraint export, mapped path inventory and independent STA readback.
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};
use std::fs;
use std::path::{Path, PathBuf};
use std::process::{Command, ExitCode};
use std::time::{Duration, SystemTime};

type Result<T> = std::result::Result<T, String>;
macro_rules! ensure {
    ($condition:expr, $($arg:tt)*) => {
        if !$condition {
            return Err(format!($($arg)*));
        }
    }
}
mod board;
mod constraints;
mod endpoints;
mod inputs;
mod mapping;
mod sta;
use constraints::{fs_value, Intent};
use inputs::{digest, Options, Pins, Profile};

fn string(value: &Value) -> Result<&str> {
    value
        .as_str()
        .ok_or_else(|| format!("E_INPUT: expected string, got {value}"))
}
fn array(value: &Value) -> Result<&[Value]> {
    value
        .as_array()
        .map(Vec::as_slice)
        .ok_or_else(|| format!("E_INPUT: expected array, got {value}"))
}
fn object(value: &Value) -> Result<&serde_json::Map<String, Value>> {
    value
        .as_object()
        .ok_or_else(|| format!("E_INPUT: expected object, got {value}"))
}
fn usize_value(value: &Value) -> Result<usize> {
    value
        .as_u64()
        .and_then(|n| usize::try_from(n).ok())
        .ok_or_else(|| format!("E_INPUT: expected unsigned integer, got {value}"))
}
fn entries(value: &Value) -> impl Iterator<Item = (&String, &Value)> {
    value.as_object().into_iter().flatten()
}
fn id(key: &str) -> Result<&str> {
    ensure!(
        !key.is_empty()
            && key.bytes().enumerate().all(|(i, b)| b == b'_'
                || b.is_ascii_alphabetic()
                || (i > 0 && b.is_ascii_digit())),
        "E_NAME: expected identifier, got {key:?}"
    );
    Ok(key)
}
fn io(err: std::io::Error) -> String {
    format!("E_IO: {err}")
}
fn json_file(path: &Path) -> Result<Value> {
    serde_json::from_slice(&fs::read(path).map_err(io)?)
        .map_err(|e| format!("E_INPUT: {}: {e}", path.display()))
}

pub(crate) fn run(args: impl Iterator<Item = String>) -> Result<ExitCode> {
    dispatch(args, false)
}
pub(super) fn dispatch(args: impl Iterator<Item = String>, crossing: bool) -> Result<ExitCode> {
    let args: Vec<_> = args.collect();
    if args.iter().any(|s| matches!(s.as_str(), "-h" | "--help")) {
        println!("{}", inputs::HELP);
        return Ok(ExitCode::SUCCESS);
    }
    match Options::parse(args.into_iter(), crossing).and_then(execute) {
        Ok(mut report) => {
            for view in report["views"]
                .as_object_mut()
                .into_iter()
                .flat_map(|o| o.values_mut())
            {
                if let Some(map) = view.as_object_mut() {
                    map.remove("checks");
                    map.remove("points");
                }
            }
            println!(
                "{}",
                json!({"top":report["top"],"status":report["status"],"views":report["views"],"scope":report["scope"],
                "ports":report["endpoint_inventory"]["counts"],"unresolved":report["unresolved"],"verified":report["verified"]})
            );
            Ok(match report["status"].as_str() {
                Some("violated") => ExitCode::FAILURE,
                Some("unresolved") => ExitCode::from(3),
                _ => ExitCode::SUCCESS,
            })
        }
        Err(error) => {
            let code = error
                .split(':')
                .next()
                .filter(|s| s.starts_with("E_"))
                .unwrap_or("E_TIMING");
            eprintln!("{}", json!({"status":"error","code":code,"error":error}));
            Ok(ExitCode::from(2))
        }
    }
}

struct Scratch(PathBuf);
impl Scratch {
    fn new() -> Result<Self> {
        let nonce = SystemTime::now()
            .duration_since(SystemTime::UNIX_EPOCH)
            .map_err(|e| e.to_string())?
            .as_nanos();
        let dir = std::env::temp_dir().join(format!("xumi-sta-{}-{nonce}", std::process::id()));
        let mut builder = fs::DirBuilder::new();
        #[cfg(unix)]
        {
            use std::os::unix::fs::DirBuilderExt;
            builder.mode(0o700);
        }
        builder.create(&dir).map_err(io)?;
        Ok(Self(dir))
    }
}
impl Drop for Scratch {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

fn command(exe: &Path, work: &Path, args: &[&str]) -> Result<String> {
    let output = super::process::checked(
        Command::new(exe).current_dir(work).args(args),
        Duration::from_secs(240),
    )?;
    let warnings = String::from_utf8_lossy(&output.stderr);
    ensure!(
        !warnings
            .lines()
            .any(|s| s.starts_with("Warning:") && args.contains(&"-exit")),
        "E_STA: {warnings}"
    );
    String::from_utf8(output.stdout).map_err(|e| format!("E_TOOL: {e}"))
}

fn analyze(
    opt: &Options,
    work: &Path,
    inputs: &mut Pins,
    profile: &Profile,
    record: &mut Value,
) -> Result<BTreeMap<String, Vec<u8>>> {
    let models = inputs::models(opt, &profile.device, inputs)?;
    for (key, path) in &opt.tools {
        inputs.read(path)?;
        let mut tool = json!({"sha256":inputs.0[path],"path":path});
        if key != "abc" {
            let flag = if key == "yosys" { "-V" } else { "-version" };
            let text = command(path, work, &[flag])?;
            tool["version"] = json!(text.trim());
        }
        record["tools"][key] = tool;
    }
    ensure!(
        record["tools"]["sta"]["version"] == profile.toolchain.sta_version,
        "E_TOOLCHAIN: expected OpenSTA {}",
        profile.toolchain.sta_version
    );
    let map = &profile.device.map_corner;
    record["map_corner"] = json!(map);
    record["corners"] = json!(opt.corners);
    for name in models.keys() {
        record["liberty"][name] = json!(profile.device.models[name].sha256);
    }
    fs::write(work.join("map.lib"), &models[map]).map_err(io)?;
    #[cfg(unix)]
    std::os::unix::fs::symlink(&opt.tools["abc"], work.join("abc")).map_err(io)?;
    let top = string(&record["top"])?;
    let base = format!("read_rtlil design.rtlil\nhierarchy -check -top {top}\n");
    let yosys = &opt.tools["yosys"];
    if !opt.crossing {
        fs::write(work.join("raw.ys"), format!("{base}write_json raw.json\n")).map_err(io)?;
        command(yosys, work, &["-s", "raw.ys"])?;
    }
    fs::write(
        work.join("map.ys"),
        base + &mapping::MAP.replace("TOP", top),
    )
    .map_err(io)?;
    command(yosys, work, &["-s", "map.ys"])?;
    Ok(models)
}

fn execute(mut opt: Options) -> Result<Value> {
    let tmp = Scratch::new()?;
    let work = &tmp.0;
    let mut inputs = Pins::default();
    let (profile, target) = inputs::profile(&opt, &mut inputs)?;
    let (meta, graph) = opt.compile(work)?;
    let spec = match &opt.relation {
        Some(path) => inputs.toml(Path::new(path))?,
        None => Value::Null,
    };
    let mut intent = Intent::new(&meta, &graph, spec, opt.crossing)?;
    let scope = if opt.crossing {
        "two-stage synchronizers"
    } else if intent.spec.is_null() {
        "single primary clock"
    } else {
        "two primary clocks"
    };
    let mut report = json!({"format":"xumi-native-sta-v1","scope":scope,"status":"not_run","top":intent.top,
        "tools":{"xumi":{"version":env!("CARGO_PKG_VERSION"),"sha256":digest(fs::read(std::env::current_exe().map_err(io)?).map_err(io)?) }},
        "target":target,"relation":intent.spec,"project":opt.project,"parameters":meta["timing"]["parameters"],
        "sources":meta["sources"],"timing_files":meta["timing_files"],"time_unit":"fs","clocks":intent.clocks,
        "ports":intent.ports,"unconstrained_io":meta["timing"]["unconstrained_io"],
        "views":{},"unresolved":[],"post_route":"not_run","recovery_removal":"not_run","cdc_protocol":"not_run"});
    let mut artifacts: Vec<_> = [
        "design.ir",
        "design.netmap",
        "design.timing",
        "design.rtlil",
        "design.sdc",
    ]
    .map(String::from)
    .into();
    let mut inventory = None;
    let mut models = BTreeMap::new();
    if !opt.export {
        if opt.corners.is_empty() {
            opt.corners = profile.device.corners.clone();
        }
        models = analyze(&opt, work, &mut inputs, &profile, &mut report)?;
        artifacts.extend(["map.ys", "mapped.v", "cells.json"].map(String::from));
        let inv = mapping::inspect(work, &meta, &graph, &mut intent, &profile)?;
        if opt.crossing {
            command(
                &opt.tools["yosys"],
                work,
                &["-p", "read_verilog board.v; write_json board.json"],
            )?;
            board::verify(work, &intent, &profile.primitive)?;
            artifacts.extend(["board.v", "board.json"].map(String::from));
            report["full_design"] = json!("not_run");
        } else {
            artifacts.extend(["raw.ys", "raw.json"].map(String::from));
        }
        report["resources"] = inv.resources.clone();
        report["endpoint_inventory"] = inv.endpoints.clone();
        report["chains"] = json!(intent.chains);
        inventory = Some(inv);
    }
    let sdc = intent.sdc(&profile, None)?;
    if let Some(check) = &opt.check {
        ensure!(
            fs::read(check).map_err(io)? == sdc.as_bytes(),
            "E_SDC: expected canonical constraints in {check}"
        );
    }
    fs::write(work.join("design.sdc"), sdc).map_err(io)?;
    report["inputs"] = json!(inputs.0);
    for path in &artifacts {
        report["artifacts"][path] = json!(digest(fs::read(work.join(path)).map_err(io)?));
    }
    if let Some(inv) = inventory {
        let analysis = sta::Analysis {
            work,
            intent: &intent,
            inv: &inv,
            profile: &profile,
        };
        let seed = digest(report.to_string());
        let mut violated = false;
        for name in &opt.corners {
            fs::write(work.join("view.lib"), &models[name]).map_err(io)?;
            let view = analysis.corner(&opt.tools["sta"], name, &seed)?;
            violated |= view["violations"] != 0;
            report["views"][name] = view;
            for suffix in ["sdc", "precise.sdc", "tcl", "log"] {
                let path = format!("{name}.{suffix}");
                report["artifacts"][&path] = json!(digest(fs::read(work.join(&path)).map_err(io)?));
                artifacts.push(path);
            }
        }
        let unresolved: Vec<_> = intent
            .chains
            .iter()
            .filter(|c| {
                !c.waived && !matches!(intent.spec["kind"].as_str(), Some("related" | "generated"))
            })
            .map(|c| &c.first)
            .collect();
        report["status"] = json!(if violated {
            "violated"
        } else if !unresolved.is_empty() {
            "unresolved"
        } else if opt.crossing {
            "checked"
        } else {
            "met"
        });
        report["unresolved"] = json!(unresolved);
    }
    for (file, hash) in object(&meta["sources"])? {
        inputs.0.insert(file.into(), string(hash)?.into());
    }
    for file in array(&meta["timing_files"])? {
        inputs.0.insert(
            string(&file["file"])?.into(),
            string(&file["sha256"])?.into(),
        );
    }
    if let Some(path) = &opt.manifest {
        ensure!(
            crate::commands::project::inputs(path, false)? == opt.project,
            "E_CHANGED: project changed during analysis"
        );
    }
    inputs.verify()?;
    let payload = serde_json::to_vec_pretty(&report).map_err(|e| e.to_string())?;
    if let Some(path) = &opt.verify {
        ensure!(
            fs::read(path).is_ok_and(|bytes| bytes == payload),
            "E_STALE_REPORT: {}",
            path.display()
        );
        let parent = path.parent().ok_or("E_INPUT: expected report file")?;
        for name in artifacts {
            ensure!(
                fs::read(parent.join(&name)).is_ok_and(|d| report["artifacts"][&name] == digest(d)),
                "E_STALE_REPORT: missing or modified {name}"
            );
        }
    } else if let Some(dir) = opt.out {
        fs::create_dir_all(&dir).map_err(io)?;
        ensure!(
            fs::read_dir(&dir).map_err(io)?.next().is_none(),
            "E_OUTPUT: expected empty directory {}",
            dir.display()
        );
        for name in artifacts {
            let data = fs::read(work.join(&name)).map_err(io)?;
            ensure!(
                report["artifacts"][&name] == digest(&data),
                "E_CHANGED: artifact {name} changed during STA"
            );
            fs::write(dir.join(name), data).map_err(io)?;
        }
        fs::write(dir.join("report.json"), payload).map_err(io)?;
    }
    report["verified"] = json!(opt.verify.is_some());
    Ok(report)
}
