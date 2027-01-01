//! All costs refer to one elaborated snapshot. In particular, do not rebuild
//! each output in another xumi process after reporting the source locations.
mod cells;
mod compare;
mod inventory;
pub(crate) use inventory::inventory;
mod synthesis;

use crate::{commands::project, diff, read_source, DesignArgs};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::fmt::Write as _;
use std::fs;
use std::path::Path;
use std::process::ExitCode;
use xumi::project::Build;
use xumi::SavedMap;

const HELP: &str = "Usage: xumi resources FILE.xum [design options] [--verify-map MAP]
       xumi resources xumi.toml [--events]
       Either form accepts [--synth sv|v|rtlil|gates|all --yosys PATH]
           [--compare BASE.json] [--verify-report REPORT.json] [--budget LIMITS.toml]
Report logical state by definition and instance as JSON. With explicit Yosys,
measure generic cells, not physical timing or technology area. Budget rules:
[[rule]]
metric = \"sv.mapped.flops\"
max = 32
max_delta = 4   # needs --compare or xumi diff
Exit: 0 success, 1 invalid input, 2 exceeded, 3 tool failure, 4 incomparable,
5 uncovered rule. Use xumi diff OLD NEW with the same --synth and --budget options.";

const FORMAT: &str = "xumi-resources-v2";
const TARGETS: [&str; 4] = ["sv", "v", "rtlil", "gates"];

fn hex(bytes: &[u8]) -> String {
    let mut out = String::with_capacity(64);
    for byte in bytes {
        write!(out, "{byte:02x}").unwrap();
    }
    out
}

fn digest(bytes: impl AsRef<[u8]>) -> String {
    hex(&Sha256::digest(bytes))
}

fn file_digest(path: &Path) -> Result<String, String> {
    use std::io::Read;
    let mut file = fs::File::open(path).map_err(|e| format!("{}: {e}", path.display()))?;
    let mut state = Sha256::new();
    let mut buf = [0; 65536];
    loop {
        let n = file
            .read(&mut buf)
            .map_err(|e| format!("{}: {e}", path.display()))?;
        if n == 0 {
            return Ok(hex(&state.finalize()));
        }
        state.update(&buf[..n]);
    }
}

fn fingerprint(json: &Value) -> String {
    digest(serde_json::to_vec(json).expect("serializable report"))
}

fn seal(report: &mut Value) {
    report["report_sha256"] = json!(fingerprint(report));
}

fn saved(path: &str) -> Result<Value, String> {
    let mut report: Value = serde_json::from_str(&read_source(path)?)
        .map_err(|e| format!("{path}: E_STALE_REPORT: {e}"))?;
    if report["format"] != FORMAT {
        return Err(format!("{path}: E_STALE_REPORT: expected {FORMAT}"));
    }
    let expected = report
        .as_object_mut()
        .unwrap()
        .remove("report_sha256")
        .ok_or_else(|| format!("{path}: E_STALE_REPORT: missing report_sha256"))?;
    if expected != fingerprint(&report) {
        return Err(format!(
            "{path}: E_STALE_REPORT: resource report digest mismatch"
        ));
    }
    report["report_sha256"] = expected;
    Ok(report)
}

#[derive(Default)]
pub(crate) struct DiffOptions {
    target: Option<String>,
    yosys: Option<String>,
    budget: Option<String>,
    sides: Option<[DesignArgs; 2]>,
}

impl DiffOptions {
    pub(crate) fn option(
        &mut self,
        arg: &str,
        mut take: impl FnMut() -> Result<String, String>,
    ) -> Result<bool, String> {
        let slot = match arg {
            "--synth" => &mut self.target,
            "--yosys" => &mut self.yosys,
            "--budget" => &mut self.budget,
            _ => return Ok(false),
        };
        if slot.is_some() {
            return Err(format!("duplicate {arg}"));
        }
        *slot = Some(take()?);
        Ok(true)
    }

    pub(crate) fn bind(&mut self, sides: [&DesignArgs; 2]) {
        if self.target.is_some() || self.budget.is_some() || self.yosys.is_some() {
            self.sides = Some(sides.map(Clone::clone));
        }
    }

    fn targets(&self) -> Result<Vec<&str>, String> {
        match (self.target.as_deref(), &self.yosys) {
            (None, None) => Ok(vec![]),
            (None, _) => Err("--yosys requires --synth".into()),
            (_, None) => Err("--synth requires --yosys PATH".into()),
            (Some("all"), _) => Ok(TARGETS.to_vec()),
            (Some(t), _) if TARGETS.contains(&t) => Ok(vec![t]),
            _ => Err("expected --synth sv|v|rtlil|gates|all".into()),
        }
    }

    pub(crate) fn compare(
        &self,
        old: &Build,
        new: &Build,
        report: &mut Value,
    ) -> Result<(), String> {
        let Some(inputs) = self.sides.as_ref() else {
            return Ok(());
        };
        let sides = [
            Input {
                build: old,
                summary: &report["old"],
                options: &inputs[0],
                project: None,
            },
            Input {
                build: new,
                summary: &report["new"],
                options: &inputs[1],
                project: None,
            },
        ];
        report["synthesis"] = self.measure(&sides, None, None)?;
        Ok(())
    }

    // Both the stand-alone command and optional diff use the same recipe,
    // comparability checks and budget interpretation.
    fn measure(
        &self,
        sides: &[Input<'_>],
        baseline: Option<Value>,
        saved: Option<SavedMap>,
    ) -> Result<Value, String> {
        let targets = self.targets();
        // Only the single-design command accepts a saved map. Its diagnostics
        // precede synthesis option and budget errors, even with no valid target.
        let mut verified = if let Some(saved) = saved {
            let build = sides[0].build;
            let generated = build
                .netmap_with_outputs(true, targets.as_deref().unwrap_or_default())
                .map_err(diagnostic)?;
            saved
                .verify_generated_netmap(build, &generated.0)
                .map_err(diagnostic)?;
            Some(generated)
        } else {
            None
        };
        let targets = targets?;
        let rules = compare::rules(self.budget.as_deref())?;
        // A logical-only run can be mounted in an environment without procfs.
        let binary = std::env::current_exe()
            .or_else(|e| {
                std::env::args_os()
                    .next()
                    .map(std::path::PathBuf::from)
                    .filter(|p| p.is_absolute() || p.components().count() > 1)
                    .ok_or(e)
            })
            .map_err(|e| format!("E_TOOL: cannot identify compiler: {e}"))?;
        let compiler = json!({"version":env!("CARGO_PKG_VERSION"),"sha256":file_digest(&binary)?});
        let mut reports = Vec::new();
        for input in sides {
            let (map, texts) = match verified.take() {
                Some(generated) => generated,
                None => input
                    .build
                    .netmap_with_outputs(true, &targets)
                    .map_err(diagnostic)?,
            };
            let (report, map) = input.inventory(&compiler, &targets, map)?;
            reports.push((report, map, texts));
        }
        if let Some(path) = &self.yosys {
            let mut synth = || -> Result<(), String> {
                let tool = synthesis::Yosys::open(path)?;
                for (report, map, texts) in &mut reports {
                    for target in &targets {
                        let rtl = texts.remove(*target).expect("requested synthesis output");
                        if report["outputs"][target] != digest(&rtl) {
                            return Err(format!("{target}: E_STALE_MAP: hardware output differs"));
                        }
                        let measured = tool.measure(target, &rtl, report, map)?;
                        report["generic"][target] = measured;
                    }
                    report["yosys"] = tool.identity.clone();
                }
                tool.verify()
            };
            if let Err(message) = synth() {
                return Ok(json!({"status":"tool_failed","code":"E_TOOL","message":message}));
            }
        }
        let mut snapshots = vec![];
        for (input, (mut report, _, _)) in sides.iter().zip(reports) {
            input.check_files(&report)?;
            report["status"] = json!("ok");
            snapshots.push(report);
        }
        let mut current = snapshots.pop().unwrap();
        let pair = sides.len() == 2;
        let before = if let Some(mut old) = snapshots.pop() {
            seal(&mut old);
            Some(old)
        } else {
            baseline
        };
        let mut checks = compare::assess(before.as_ref(), &current, &rules)?;
        if pair {
            seal(&mut current);
            checks["old"] = before.unwrap();
            checks["new"] = current;
            Ok(checks)
        } else {
            current
                .as_object_mut()
                .unwrap()
                .append(checks.as_object_mut().unwrap());
            seal(&mut current);
            Ok(current)
        }
    }
}

fn diagnostic(e: xumi::Error) -> String {
    format!(
        "{}:{}:{}: {}: {}",
        e.source.as_deref().unwrap_or("design"),
        e.at.line,
        e.at.column,
        e.code,
        e.message
    )
}

struct Input<'a> {
    build: &'a Build,
    summary: &'a Value,
    options: &'a DesignArgs,
    project: Option<Value>,
}

impl<'a> Input<'a> {
    fn inventory(
        &self,
        compiler: &Value,
        targets: &[&str],
        mut map: Value,
    ) -> Result<(Value, Value), String> {
        let build = self.build;
        let ir = build.dump();
        let mut result = inventory::inventory(build, &map, &ir)?;
        let root = &map["definitions"][&build.top];
        let mut inputs = json!({
            "top": root["source"],"sources":map["sources"],"timing":map["timing_files"],
            "images": build.images().iter().map(|(k,v)|(k,digest(v))).collect::<std::collections::BTreeMap<_,_>>(),
        });
        let args = self.options;
        inputs["params"] = json!(args.params);
        inputs["image_files"] = json!(args.images);
        inputs["libraries"] = json!(args.libraries);
        inputs["library_roots"] = json!(args.library_roots);
        inputs["extensions"] = json!(args.package_dirs);
        inputs["extension_lock"] = json!(args.lock_file);
        if let Some(project) = &self.project {
            inputs["project_key"] = project["key"].clone();
            inputs["project_inputs_sha256"] = json!(fingerprint(&project["inputs"]));
            inputs["traces"] = project["traces"].clone();
        }
        let outputs: serde_json::Map<_, _> = TARGETS
            .iter()
            .map(|t| (t.to_string(), map["outputs"][t]["sha256"].clone()))
            .collect();
        let mut metadata = json!({
            "format": FORMAT, "top":build.top,"parameters":root["parameters"],
            "compiler":compiler,"yosys":null,"generic":{},"outputs":outputs,
            "generic_not_run":TARGETS.into_iter().filter(|t| !targets.contains(t)).collect::<Vec<_>>(),
            "netmap_sha256":fingerprint(&map),"ir_sha256":fingerprint(&ir),"inputs_sha256":fingerprint(&inputs),
            "device":"not_run","sta":"not_run","power":"not_run",
            "metrics": self.summary["metrics"]
        });
        result
            .as_object_mut()
            .unwrap()
            .append(metadata.as_object_mut().unwrap());
        result["inputs"] = inputs;
        // Per-gate provenance is covered by the complete map fingerprint.
        // Only module and instance names are needed for Yosys attribution.
        for def in map["definitions"].as_object_mut().unwrap().values_mut() {
            def.as_object_mut()
                .unwrap()
                .retain(|k, _| k == "instances" || TARGETS.contains(&k.as_str()));
        }
        Ok((result, map))
    }

    fn check_files(&self, report: &Value) -> Result<(), String> {
        for (path, contents) in self.build.source_files() {
            if read_source(path)? != contents {
                return Err(format!(
                    "{path}: E_CHANGED: source changed during measurement"
                ));
            }
        }
        for timing in report["inputs"]["timing"].as_array().unwrap() {
            let path = timing["file"].as_str().unwrap();
            if timing["sha256"] != file_digest(Path::new(path))? {
                return Err(format!(
                    "{path}: E_CHANGED: constraints changed during measurement"
                ));
            }
        }
        for (name, path) in &self.options.images {
            if read_source(path)? != self.build.images()[name] {
                return Err(format!(
                    "{path}: E_CHANGED: image changed during measurement"
                ));
            }
        }
        Ok(())
    }
}

fn exit(report: &Value) -> ExitCode {
    match report["status"].as_str() {
        Some("exceeded") => ExitCode::from(2),
        Some("tool_failed") => ExitCode::from(3),
        Some("incomparable") => ExitCode::from(4),
        Some("uncovered") => ExitCode::from(5),
        _ => ExitCode::SUCCESS,
    }
}

pub(crate) fn status(report: &Value) -> ExitCode {
    exit(&report["synthesis"])
}

pub(crate) fn render(report: &Value) -> String {
    let s = &report["synthesis"];
    if s.is_null() {
        return String::new();
    }
    if let Some(message) = s["message"].as_str() {
        return format!("{}: {message}\n", s["status"].as_str().unwrap());
    }
    let mut out = String::new();
    if let Some(targets) = s["new"]["generic"].as_object() {
        for (target, current) in targets {
            let left = &s["old"]["generic"][target];
            writeln!(
                out,
                "Yosys {target} (raw memories; flattened generic cells):"
            )
            .unwrap();
            for (stage, metric) in [
                ("mapped", "area_cells"),
                ("mapped", "flops"),
                ("mapped", "latches"),
                ("mapped", "comb_cells"),
                ("mapped", "comb_levels"),
                ("raw", "storage_bits"),
                ("raw", "bank_mismatch_count"),
            ] {
                writeln!(
                    out,
                    "  {stage}.{metric}: {} -> {}",
                    left[stage][metric], current[stage][metric]
                )
                .unwrap();
            }
        }
    }
    if let Some(rules) = s["budget"].as_array() {
        for rule in rules {
            let scope = rule["path"]
                .as_str()
                .map(|p| format!(" {p}"))
                .unwrap_or_default();
            write!(
                out,
                "budget{scope} {}: {} (actual {})",
                rule["metric"].as_str().unwrap(),
                rule["status"].as_str().unwrap(),
                rule["actual"]
            )
            .unwrap();
            for key in ["max", "delta", "max_delta"] {
                if !rule[key].is_null() {
                    write!(out, ", {key} {}", rule[key]).unwrap();
                }
            }
            out.push('\n');
        }
    }
    if s["status"] != "ok" {
        writeln!(
            out,
            "{}: check resource rules",
            s["status"].as_str().unwrap()
        )
        .unwrap();
    }
    out
}

fn manifest(path: &str, events: bool) -> Result<(String, DesignArgs, Value), String> {
    let reply = project::build(Path::new(path), events)?;
    let root = &reply["units"][reply["unit"].as_str().unwrap()];
    let mut report = json!({"design":reply["design"],"inputs":reply["inputs"],"lock":reply["lock"],
        "key":root["key"],"traces":root["traces"],"signature":root["signature"]});
    // Project signatures are relative to the manifest, design options absolute.
    let manifest = fs::canonicalize(path).map_err(|e| format!("{path}: {e}"))?;
    let base = crate::containing_dir(&manifest);
    report["signature"]["source"] = json!(crate::source_key(
        &base.join(root["signature"]["source"].as_str().unwrap())
    ));
    let design = &report["design"];
    let mut args = DesignArgs::default();
    for (field, flag) in [
        ("libs", "--lib"),
        ("timing", "--timing"),
        ("library_roots", "--library-root"),
    ] {
        for value in design[field]
            .as_array()
            .ok_or_else(|| format!("E_PROJECT: missing {field}"))?
        {
            args.option(flag, || {
                Ok(value
                    .as_str()
                    .ok_or("E_PROJECT: expected path")?
                    .to_string())
            })?;
        }
    }
    for (field, flag) in [
        ("libraries", "--library"),
        ("images", "--image"),
        ("params", "-P"),
    ] {
        for (key, value) in design[field]
            .as_object()
            .ok_or_else(|| format!("E_PROJECT: missing {field}"))?
        {
            let raw = if field == "params" {
                value.to_string()
            } else {
                value
                    .as_str()
                    .ok_or("E_PROJECT: expected path")?
                    .to_string()
            };
            args.option(flag, || Ok(format!("{key}={raw}")))?;
        }
    }
    Ok((
        design["top"]
            .as_str()
            .ok_or("E_PROJECT: missing top")?
            .to_string(),
        args,
        report,
    ))
}

pub(crate) fn run(mut args: impl Iterator<Item = String>) -> Result<ExitCode, String> {
    let source = args.next().ok_or(HELP)?;
    if matches!(source.as_str(), "-h" | "--help") {
        println!("{HELP}");
        return Ok(ExitCode::SUCCESS);
    }
    let mut opts = DiffOptions::default();
    let mut design = DesignArgs::default();
    let (mut map, mut baseline, mut verify) = (None, None, None);
    let mut events = false;
    while let Some(arg) = args.next() {
        let mut take = || {
            args.next()
                .ok_or_else(|| format!("missing argument after {arg}"))
        };
        match arg.as_str() {
            "--verify-map" if map.is_none() => map = Some(take()?),
            "--compare" if baseline.is_none() => baseline = Some(take()?),
            "--verify-report" if verify.is_none() => verify = Some(take()?),
            "--events" if !events => events = true,
            "--json" => (),
            _ if opts.option(&arg, &mut take)? => (),
            _ if !source.ends_with(".toml") && design.option(&arg, take)? => (),
            _ => return Err(format!("unexpected argument {arg}\n{HELP}")),
        }
    }
    let (top, design, project_snapshot) = if source.ends_with(".toml") {
        let (top, design, project) = manifest(&source, events)?;
        (top, design, Some(project))
    } else {
        if events {
            return Err("--events requires a project manifest".into());
        }
        (source.clone(), design, None)
    };
    let baseline = baseline.as_deref().map(saved).transpose()?;
    let (build, summary) = diff::elaborate(top, design.clone())?;
    if let Some(prior) = &project_snapshot {
        if prior["signature"] != build.signature() {
            return Err("E_CHANGED: project and resource signatures differ".into());
        }
    }
    for notice in build.notices() {
        eprintln!("{notice}");
    }
    let saved_map = if let Some(path) = map {
        let saved = SavedMap::parse(&read_source(&path)?)
            .map_err(|e| format!("{path}: E_STALE_MAP: {e}"))?;
        if !saved.direct() {
            return Err(format!("{path}: E_STALE_MAP: expected xumi-netmap-v1"));
        }
        Some(saved)
    } else {
        None
    };
    let input = Input {
        build: &build,
        summary: &summary,
        options: &design,
        project: project_snapshot,
    };
    let report = opts.measure(std::slice::from_ref(&input), baseline, saved_map)?;
    if let Some(prior) = input.project {
        let lockfile = Path::new(prior["design"]["lockfile"].as_str().unwrap());
        let locked = prior["design"]["dependencies"] == true
            || lockfile.try_exists().map_err(|e| e.to_string())?;
        let after = project::inputs(Path::new(&source), locked)?;
        if ["design", "inputs", "lock"]
            .iter()
            .any(|k| prior[k] != after[k])
        {
            return Err("E_CHANGED: project changed during measurement".into());
        }
    }
    if report["status"] != "tool_failed" {
        if let Some(path) = verify {
            if saved(&path)? != report {
                return Err(format!(
                    "{path}: E_STALE_REPORT: resource report differs from fresh build"
                ));
            }
        }
    }
    let code = exit(&report);
    crate::deliver(report, None, std::iter::empty()).map(|_| code)
}
