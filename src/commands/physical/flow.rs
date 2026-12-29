//! Fixed Yosys/nextpnr/ASC protocol. The selected package supplies the
//! synthesis pass, part, footprint, resource classes and tile layout.
use super::{config, directory, put, readback, replay::Bench, report, text, Build, Clock, Inputs};
use crate::commands::process;
use serde_json::{json, Value};
use std::collections::BTreeMap;
use std::fs;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::time::{Duration, SystemTime};

const TIMEOUT: Duration = Duration::from_secs(120);

pub(super) struct Tools {
    pub(super) paths: BTreeMap<String, PathBuf>,
    pub(super) model: String,
    stamps: Vec<(PathBuf, u64, SystemTime)>,
}

fn stamp(path: &Path) -> Result<(PathBuf, u64, SystemTime), String> {
    let meta = path
        .metadata()
        .map_err(|e| format!("{}: {e}", path.display()))?;
    Ok((
        path.canonicalize().map_err(|e| e.to_string())?,
        meta.len(),
        meta.modified().map_err(|e| e.to_string())?,
    ))
}

impl Tools {
    pub(super) fn load(file: &Path) -> Result<Self, String> {
        let mut paths: BTreeMap<String, PathBuf> = config(file)?;
        if paths.keys().map(String::as_str).ne([
            "iverilog", "model", "nextpnr", "pack", "unpack", "vvp", "yosys",
        ]) {
            return Err(
                "expected toolchain entries iverilog, model, nextpnr, pack, unpack, vvp, yosys"
                    .into(),
            );
        }
        for (name, path) in &mut paths {
            *path = file.parent().unwrap_or(Path::new("")).join(&*path);
            if name != "model" {
                *path = crate::extensions::native_tool(path.to_str().ok_or("invalid tool path")?)?;
            }
        }
        let stamps = paths.values().map(|p| stamp(p)).collect::<Result<_, _>>()?;
        let model = text(&paths["model"])?;
        if model.trim().is_empty() {
            return Err("missing executable HDL model".into());
        }
        Ok(Self {
            paths,
            model,
            stamps,
        })
    }
    pub(super) fn verify(&self) -> Result<(), String> {
        for (path, before) in self.paths.values().zip(&self.stamps) {
            if stamp(path)? != *before {
                return Err(format!(
                    "E_PHYSICAL_IDENTITY: {} changed during implementation",
                    path.display()
                ));
            }
        }
        Ok(())
    }
    pub(super) fn versions(&self, path: &Path) -> Result<Value, String> {
        let mut versions = json!({});
        for (name, flag) in [
            ("yosys", "-V"),
            ("nextpnr", "--version"),
            ("iverilog", "-V"),
            ("vvp", "-V"),
        ] {
            let output = process::checked(
                Command::new(&self.paths[name]).current_dir(path).arg(flag),
                TIMEOUT,
            )?;
            let first = String::from_utf8_lossy(&output.stdout)
                .lines()
                .chain(String::from_utf8_lossy(&output.stderr).lines())
                .find(|s| !s.trim().is_empty())
                .ok_or_else(|| format!("{name}: missing version"))?
                .to_string();
            versions[name] = json!(first);
        }
        Ok(versions)
    }
    pub(super) fn run(
        &self,
        path: &Path,
        name: &str,
        args: &[&str],
        log: &str,
    ) -> Result<String, String> {
        let result = process::checked(
            Command::new(&self.paths[name]).current_dir(path).args(args),
            TIMEOUT,
        )?;
        if !result.stderr.is_empty() {
            put(&path.join(format!("{log}.log")), &result.stderr)?;
        }
        if !result.stdout.is_empty() {
            put(&path.join(format!("{log}.out")), &result.stdout)?;
        }
        String::from_utf8(result.stdout).map_err(|e| format!("{name}: {e}"))
    }
}

fn json_file(path: &Path) -> Result<Value, String> {
    serde_json::from_str(&text(path)?).map_err(|e| format!("{}: {e}", path.display()))
}

fn inventory(module: &Value) -> Result<BTreeMap<String, i64>, String> {
    let mut counts = BTreeMap::new();
    for cell in module["cells"]
        .as_object()
        .ok_or("missing cells in implementation")?
        .values()
    {
        let kind = cell["type"].as_str().ok_or("missing cell type")?;
        if kind != "$scopeinfo" {
            *counts.entry(kind.to_string()).or_default() += 1;
        }
    }
    Ok(counts)
}

fn capacity(log: &str) -> Option<String> {
    if !log.contains("no BELs remaining") && !log.contains("Unable to find a placement location") {
        return None;
    }
    log.lines().find_map(|line| {
        let (name, usage) = line.strip_prefix("Info:")?.trim().split_once(':')?;
        let (used, available) = usage.split_once('/')?;
        let used = used.trim().parse::<u64>().ok()?;
        let available = available.split_whitespace().next()?.parse::<u64>().ok()?;
        (used > available).then(|| format!("{name}: {used}/{available}"))
    })
}

fn route(inputs: &Inputs, path: &Path, clock: &Clock, seed: u32) -> Result<String, String> {
    let part = &inputs.target.part;
    let frequency = 1_000_000.0 / clock.period_ps as f64;
    put(&path.join("pins.pcf"), &inputs.pcf)?;
    let output = process::capture(
        Command::new(&inputs.tools.paths["nextpnr"])
            .current_dir(path)
            .args([
                &format!("--{part}"),
                "--package",
                &inputs.package.packages[part],
                "--json",
                "../mapped.json",
                "--pcf",
                "pins.pcf",
                "--freq",
                &frequency.to_string(),
                "--seed",
                &seed.to_string(),
                "--threads",
                "1",
                "--placer",
                "heap",
                "--router",
                "router1",
                "--timing-allow-fail",
                "--report",
                "report.json",
                "--detailed-timing-report",
                "--write",
                "routed.json",
                "--sdf",
                "delay.sdf",
                "--asc",
                "design.asc",
            ]),
        TIMEOUT,
    )?;
    let log = String::from_utf8_lossy(&output.stderr);
    put(&path.join("route.log"), log.as_bytes())?;
    if !output.status.success() {
        if let Some(problem) = capacity(&log) {
            return Err(format!("E_PHYSICAL_CAPACITY: {problem}; no routed result"));
        }
        let tail =
            String::from_utf8_lossy(&output.stderr[output.stderr.len().saturating_sub(1200)..]);
        return Err(format!("E_PHYSICAL_ROUTE: {}: {tail}", output.status));
    }
    if !log.contains("Program finished normally.")
        || log.lines().any(|l| l.trim_start().starts_with("ERROR:"))
    {
        return Err(format!(
            "E_PHYSICAL_ROUTE: check {}",
            path.join("route.log").display()
        ));
    }
    Ok(log.into_owned())
}

fn simulate_routed(
    inputs: &Inputs,
    bench: &Bench,
    path: &Path,
    top: &str,
    kind: &str,
    cells: &BTreeMap<String, i64>,
) -> Result<Value, String> {
    let rename = if top == "top" {
        String::new()
    } else {
        format!("rename top {top};")
    };
    let script = format!("read_json {kind}.json; {rename} write_verilog -noattr {kind}.v");
    inputs
        .tools
        .run(path, "yosys", &["-qp", &script], &format!("{kind}.export"))?;
    bench.simulate(path, &inputs.tools, &inputs.package.define, kind, cells)
}

fn read_bits(path: &Path, inputs: &Inputs, routed: &mut Value) -> Result<Value, String> {
    let tools = &inputs.tools;
    tools.run(path, "pack", &["design.asc", "design.bin"], "pack")?;
    tools.run(path, "unpack", &["design.bin", "unpacked.asc"], "unpack")?;
    tools.run(path, "pack", &["unpacked.asc", "roundtrip.bin"], "repack")?;
    let bytes = fs::read(path.join("design.bin")).map_err(|e| e.to_string())?;
    if bytes.is_empty()
        || bytes != fs::read(path.join("roundtrip.bin")).map_err(|e| e.to_string())?
    {
        return Err("E_PHYSICAL_BITS: bitstream did not survive unpack and repack".into());
    }
    let mut status = readback::restore(
        &inputs.tiles,
        &text(&path.join("design.asc"))?,
        &text(&path.join("unpacked.asc"))?,
        routed,
    )
    .map_err(|e| format!("E_PHYSICAL_BITS: {e}"))?;
    status["bytes"] = json!(bytes.len());
    put(
        &path.join("restored.json"),
        serde_json::to_vec(routed).unwrap(),
    )?;
    Ok(status)
}

pub(super) fn implement(
    inputs: &Inputs,
    build: &Build,
    clock: &Clock,
    bench: &Bench,
    path: &Path,
) -> Result<Value, String> {
    let netlist = build
        .rtl(&inputs.target.netlist, true, false)
        .map_err(super::diagnostic)?;
    let map = build.rtl_map(true, false).map_err(super::diagnostic)?;
    put(&path.join("design.il"), netlist)?;
    put(
        &path.join("source.json"),
        serde_json::to_vec_pretty(&map).unwrap(),
    )?;
    let pkg = &inputs.package;
    let script = format!(
        "read_rtlil design.il; {} -device {} -top {} -json mapped.json; \
         check -assert; write_verilog -noattr mapped.v",
        pkg.synth, pkg.family, build.top
    );
    inputs
        .tools
        .run(path, "yosys", &["-qp", &script], "synth")?;
    let mapped = json_file(&path.join("mapped.json"))?;
    let cells = inventory(&mapped["modules"][&build.top])?;
    let mut resources = BTreeMap::<&str, i64>::new();
    for (key, kinds) in &pkg.cells {
        resources.insert(key, kinds.iter().filter_map(|name| cells.get(name)).sum());
    }
    for name in cells.keys() {
        if !pkg.cells.values().any(|kinds| kinds.contains(name)) {
            return Err(format!("E_PHYSICAL_MODEL: unclassified mapped cell {name}"));
        }
    }
    let sim = bench.simulate(path, &inputs.tools, &pkg.define, "mapped", &cells)?;
    let mut routes = vec![];
    for &seed in &inputs.target.seeds {
        let dir = path.join(seed.to_string());
        directory(&dir)?;
        let log = route(inputs, &dir, clock, seed)?;
        let mut routed = json_file(&dir.join("routed.json"))?;
        let raw = json_file(&dir.join("report.json"))?;
        let counts = inventory(&routed["modules"]["top"])?;
        let mut summary = report::route(inputs, clock, &counts, &log, &routed, &raw)?;
        summary["seed"] = json!(seed);
        summary["paths"] = report::paths(inputs, clock, &map, &mapped, &routed, &raw)?;
        summary["model"] = simulate_routed(inputs, bench, &dir, &build.top, "routed", &counts)?;
        summary["readback"] = read_bits(&dir, inputs, &mut routed)?;
        summary["readback"]["model"] =
            simulate_routed(inputs, bench, &dir, &build.top, "restored", &counts)?;
        routes.push(summary);
    }
    Ok(json!({"mapped":resources,"cells":cells,"model":sim,"routes":routes}))
}
