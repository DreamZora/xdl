//! Inspect trusted local RTL and bind a single leaf of a checked XDL snapshot.
mod contract;
mod model;
mod replay;
mod tools;

use crate::DesignArgs;
use contract::Contract;
use model::{Interface, Model};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::{collections::BTreeMap, fs, io::Write, process::ExitCode};
use tools::Work;

const USAGE: &str =
    "Usage: xdl rtl_ip [TOP.xdl] (--manifest IP.toml | --module NAME --rtl FILE...) --yosys FILE
       [-P NAME=VALUE]... [--instance TOP.path] [--lib FILE]... [--library-root DIR]...
       [--lock FILE | --write-lock FILE]
       [--sim ROWS.jsonl [--out NEW.v] | --cosim ROWS.jsonl] [--iverilog FILE --vvp FILE]
Without TOP, inspect the external module or use --cosim with independent expected outputs.
With TOP, default to binding the root. --sim compares both hardware views with the XDL
interpreter. Provide explicit executable paths. Only load trusted, self-contained RTL.";

type Params = BTreeMap<String, i32>;
type Ports = BTreeMap<String, Port>;

#[derive(Clone, Debug, Deserialize, Serialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
struct Port {
    direction: String,
    width: usize,
    #[serde(default)]
    signed: bool,
}

#[derive(Default)]
struct Args {
    source: Option<String>,
    design: DesignArgs,
    instance: Option<String>,
    manifest: Option<String>,
    rtl: Vec<String>,
    module: Option<String>,
    yosys: String,
    iverilog: String,
    vvp: String,
    sim: Option<String>,
    cosim: Option<String>,
    out: Option<String>,
    lock: Option<String>,
    write_lock: Option<String>,
}

impl Args {
    fn parse(mut args: impl Iterator<Item = String>) -> Result<Self, String> {
        let mut cfg = Self::default();
        while let Some(arg) = args.next() {
            let mut take = || {
                args.next()
                    .ok_or_else(|| format!("E_USAGE: missing value after {arg}"))
            };
            match arg.as_str() {
                "-P" | "--lib" | "--library" | "--library-root" => {
                    cfg.design.option(&arg, take)?;
                }
                "--manifest" if cfg.manifest.is_none() => cfg.manifest = Some(take()?),
                "--rtl" => cfg.rtl.push(take()?),
                "--module" if cfg.module.is_none() => cfg.module = Some(take()?),
                "--instance" if cfg.instance.is_none() => cfg.instance = Some(take()?),
                "--yosys" if cfg.yosys.is_empty() => cfg.yosys = take()?,
                "--iverilog" if cfg.iverilog.is_empty() => cfg.iverilog = take()?,
                "--vvp" if cfg.vvp.is_empty() => cfg.vvp = take()?,
                "--sim" if cfg.sim.is_none() => cfg.sim = Some(take()?),
                "--cosim" if cfg.cosim.is_none() => cfg.cosim = Some(take()?),
                "--out" if cfg.out.is_none() => cfg.out = Some(take()?),
                "--lock" if cfg.lock.is_none() => cfg.lock = Some(take()?),
                "--write-lock" if cfg.write_lock.is_none() => cfg.write_lock = Some(take()?),
                item if !item.starts_with('-') && cfg.source.is_none() => cfg.source = Some(arg),
                _ => return Err(format!("E_USAGE: invalid or duplicate argument {arg:?}")),
            }
        }
        if cfg.source.is_none()
            && (cfg.sim.is_some()
                || cfg.instance.is_some()
                || !cfg.design.libs.is_empty()
                || !cfg.design.libraries.is_empty()
                || !cfg.design.library_roots.is_empty())
        {
            return Err(
                "E_MODEL: binding and --sim require an XDL top; use --cosim for external RTL only"
                    .into(),
            );
        }
        if cfg.source.is_some() && cfg.cosim.is_some() {
            return Err("E_USAGE: with an XDL top use --sim".into());
        }
        if cfg.out.is_some() && cfg.sim.is_none() {
            return Err("E_USAGE: --out requires --sim".into());
        }
        if cfg.lock.is_some() && cfg.write_lock.is_some() {
            return Err("E_LOCK: choose --lock or --write-lock".into());
        }
        if cfg.yosys.is_empty() {
            return Err("E_TOOL: specify --yosys FILE".into());
        }
        if (cfg.sim.is_some() || cfg.cosim.is_some())
            && (cfg.iverilog.is_empty() || cfg.vvp.is_empty())
        {
            return Err("E_TOOL: replay requires --iverilog FILE and --vvp FILE".into());
        }
        Ok(cfg)
    }
}

fn read(path: &str) -> Result<Vec<u8>, String> {
    fs::read(path).map_err(|e| format!("{path}: E_IO: {e}"))
}

fn digest(bytes: impl AsRef<[u8]>) -> String {
    use std::fmt::Write;
    let mut encoded = String::with_capacity(64);
    for byte in Sha256::digest(bytes) {
        write!(encoded, "{byte:02x}").unwrap();
    }
    encoded
}

fn publish(out: Option<(&str, &str)>, lock: Option<(&str, &str)>) -> Result<(), String> {
    let mut created = Vec::new();
    for (path, data) in out.into_iter().chain(lock) {
        let result = fs::File::create_new(path).and_then(|mut file| {
            created.push(path);
            file.write_all(data.as_bytes())
        });
        if let Err(e) = result {
            for name in created {
                let _ = fs::remove_file(name);
            }
            return Err(format!("{path}: E_IO: {e}"));
        }
    }
    Ok(())
}

fn check(args: Args) -> Result<Value, String> {
    let manifest = args
        .manifest
        .as_deref()
        .map(crate::read_source)
        .transpose()?;
    let contract = Contract::load(&args, manifest.as_deref())?;
    let model = args
        .source
        .as_deref()
        .map(|top| Model::load(&args, top))
        .transpose()?;
    let params = model::parameters(&args.design.params)?;
    let requested = match &model {
        Some(m) => contract.resolve(&model::parameters(&m.leaf().parameters)?)?,
        None => contract.resolve(&params)?,
    };
    let sources = contract
        .rtl
        .iter()
        .map(|p| read(p))
        .collect::<Result<Vec<_>, _>>()?;
    let rtl=contract.rtl.iter().zip(&sources).enumerate().map(|(i,(file,data))|
        json!({"file":file,"local":format!("ip{i}.sv"),"sha256":digest(data)})).collect::<Vec<_>>();
    let lock = json!({"format":"xdl-rtl-ip-lock-v1","manifest":manifest.as_ref().map(digest),
        "rtl":rtl,"module":contract.module,"parameters":requested,"top_parameters":params,
        "instance":model.as_ref().map(|m|&m.instance),"sources":model.as_ref().map(|m|&m.mapping["sources"])});
    let lock_text = serde_json::to_string_pretty(&lock).unwrap() + "\n";
    if let Some(path) = &args.lock {
        if crate::read_source(path).map_err(|e| format!("E_LOCK: {e}"))? != lock_text {
            return Err(format!(
                "{path}: E_LOCK: IP dependency, configuration or selected instance changed"
            ));
        }
    }
    let vectors = args.sim.as_deref().or(args.cosim.as_deref());
    let text = vectors.map(crate::read_source).transpose()?;
    let work = Work::new(&args, &sources)?;
    let ip = work.inspect(&contract, &requested)?;
    let mut report = json!({"status":"inspected","module":contract.module,"parameters":ip.params,
        "ports":ip.ports,"rtl":rtl,"yosys":ip.creator,"simulation":"not_run","model":model.is_some()});
    let bound = model
        .as_ref()
        .map(|m| m.bind(&contract, &ip, &mut report))
        .transpose()?;
    if bound.is_some() || text.is_some() {
        let (top, interface, overrides) = match &model {
            Some(m) => {
                let top = report["top"].as_str().unwrap().to_owned();
                (
                    top,
                    Interface::from_design(&m.build.root().design)?,
                    Params::new(),
                )
            }
            None => {
                ip.validate_cells(contract.clock.as_deref())?;
                let interface = Interface {
                    ports: ip.ports.clone(),
                    clock: contract.clock.clone(),
                    reset: contract.reset.clone(),
                };
                (contract.module.clone(), interface, requested)
            }
        };
        work.synthesize(&top, &overrides, bound.as_deref())?;
        report["status"] = json!("checked");
        if let Some(rows) = text.as_deref() {
            report["simulation"] = json!(if model.is_some() {
                "interpreter+external"
            } else {
                "external_only"
            });
            replay::compare(
                &work,
                &top,
                &overrides,
                &interface,
                model.as_ref(),
                rows,
                &mut report,
            )?;
        }
    }
    for ((file, local), data) in contract.rtl.iter().zip(&work.files).zip(&sources) {
        if read(file)? != *data || fs::read(work.dir.join(local)).as_ref().ok() != Some(data) {
            return Err(format!("{file}: E_CHANGED: RTL changed during validation"));
        }
    }
    for (file, expected) in args
        .manifest
        .as_deref()
        .zip(manifest.as_deref())
        .into_iter()
        .chain(vectors.zip(text.as_deref()))
        .chain(args.lock.as_deref().map(|path| (path, lock_text.as_str())))
        .chain(model.iter().flat_map(|m| m.build.source_files()))
    {
        if crate::read_source(file)? != expected {
            return Err(format!(
                "{file}: E_CHANGED: input changed during validation"
            ));
        }
    }
    if let Some(data) = bound.as_deref() {
        if fs::read(work.dir.join("bound.v")).as_deref().ok() != Some(data.as_bytes()) {
            return Err("E_CHANGED: bound.v changed during validation".into());
        }
    }
    if report["status"] != "mismatch" {
        publish(
            args.out.as_deref().zip(bound.as_deref()),
            args.write_lock
                .as_deref()
                .map(|file| (file, lock_text.as_str())),
        )?;
    }
    Ok(report)
}

pub(crate) fn run(args: impl Iterator<Item = String>) -> Result<ExitCode, String> {
    let mut args = args.peekable();
    if matches!(args.peek().map(String::as_str), Some("--help" | "-h")) {
        println!("{USAGE}");
        return Ok(ExitCode::SUCCESS);
    }
    let report = Args::parse(args).and_then(check).unwrap_or_else(|error| {
        let status = if error.contains("E_PROCESS: timeout,") {
            "timeout"
        } else {
            "error"
        };
        json!({"status":status,"error":error})
    });
    println!("{report}");
    Ok(match report["status"].as_str() {
        Some("error") => ExitCode::from(2),
        Some("timeout") => ExitCode::from(4),
        Some("mismatch") => ExitCode::FAILURE,
        _ => ExitCode::SUCCESS,
    })
}
