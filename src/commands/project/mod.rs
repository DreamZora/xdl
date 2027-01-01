//! Build a closed, relocatable set of local packages. Inputs are data, not commands.
mod boundaries;
mod build;
mod delivery;
pub(crate) use delivery::{plan, protect_output, snapshot, snapshot_in, Request};
mod imports;
mod manifest;
mod matrix;
mod targets;

use manifest::{Closure, Unit, Workspace};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::collections::{BTreeMap, BTreeSet};
use std::fs;
use std::io::Read;
use std::path::{Path, PathBuf};
use std::process::ExitCode;

type Paths = BTreeMap<String, PathBuf>;
type Result<T> = std::result::Result<T, Error>;

#[derive(Debug)]
struct Error(Value);

impl Error {
    fn new(code: &'static str, message: impl Into<String>) -> Self {
        Self(json!({"status":"failed", "code":code, "message":message.into()}))
    }

    fn at(code: &'static str, path: &Path, e: impl std::fmt::Display) -> Self {
        Self::new(code, format!("{}: {e}", path.display()))
    }

    fn with(mut self, key: &str, value: impl Into<Value>) -> Self {
        self.0[key] = value.into();
        self
    }
}

fn relative(base: &Path, path: &Path) -> String {
    let count = base.iter().zip(path).take_while(|(a, b)| a == b).count();
    let mut parts = vec![".."; base.iter().count() - count];
    parts.extend(
        path.iter()
            .skip(count)
            .map(|s| s.to_str().expect("UTF-8 project paths")),
    );
    if parts.is_empty() {
        ".".into()
    } else {
        parts.join("/")
    }
}

fn rebase(base: &Path, paths: &Paths) -> BTreeMap<String, String> {
    paths
        .iter()
        .map(|(k, p)| (k.clone(), relative(base, p)))
        .collect()
}

fn valid_version(version: &str) -> bool {
    let mut parts = version.split('.');
    parts.clone().count() == 3
        && parts.all(|s| !s.is_empty() && s.bytes().all(|c| c.is_ascii_digit()))
}

fn hex(bytes: &[u8]) -> String {
    use std::fmt::Write;
    let mut out = String::with_capacity(2 * bytes.len());
    for b in bytes {
        write!(&mut out, "{b:02x}").unwrap();
    }
    out
}

fn hash(bytes: &[u8]) -> String {
    hex(&Sha256::digest(bytes))
}

fn digest(path: &Path) -> Result<String> {
    file_digest(path).map_err(|e| Error::at("E_INPUT", path, e))
}

// Project and review snapshots bind the entire executable, including static
// backends. Read it in chunks instead of retaining a second copy in memory.
pub(super) fn file_digest(path: &Path) -> std::io::Result<String> {
    let mut file = fs::File::open(path)?;
    let mut state = Sha256::new();
    let mut buf = vec![0; 65536];
    loop {
        let n = match file.read(&mut buf) {
            Err(e) if e.kind() == std::io::ErrorKind::Interrupted => continue,
            result => result?,
        };
        if n == 0 {
            return Ok(hex(&state.finalize()));
        }
        state.update(&buf[..n]);
    }
}

// xumi-lock-v1 and xumi-unit-v1 use canonical, sorted, ASCII JSON with a final LF.
fn encoded(value: &Value) -> String {
    use std::fmt::Write;
    let text = serde_json::to_string_pretty(value).expect("JSON value");
    let mut out = String::with_capacity(text.len() + 1);
    for c in text.encode_utf16() {
        if c < 127 {
            out.push(c as u8 as char);
        } else {
            write!(out, "\\u{c:04x}").unwrap();
        }
    }
    out.push('\n');
    out
}

const EMITS: [&str; 5] = ["ir", "signature", "sv", "v", "timing"];

#[derive(Default)]
struct Options {
    manifest: PathBuf,
    extensions: Vec<PathBuf>,
    inputs: bool,
    plan: bool,
    summary: bool,
    map: bool,
    output: Option<String>,
    verify: BTreeMap<String, String>,
    locked: bool,
    write_lock: bool,
    cache: Option<PathBuf>,
    config: Option<String>,
    matrix: bool,
    events: bool,
    print_notices: bool,
    unit: Option<String>,
    emit: Option<String>,
}

const HELP: &str = "Usage: xumi project MANIFEST [--extension DIR]... [--locked | --write-lock]
                     [--unit NAME | --config NAME] [--cache DIR] [--events]
                     [--emit ir|signature|sv|v|timing|rtlil|gates]
       xumi project MANIFEST --matrix [--cache DIR] [--events] [--locked] [--extension DIR]...
       xumi project MANIFEST --inputs [--config NAME] [--locked] [--extension DIR]...
       xumi project MANIFEST [--config NAME] [--locked] [--extension DIR]... --plan
       xumi project MANIFEST [--config NAME] [--events] [--summary] --emit sv|v --map -o FILE
       xumi project MANIFEST [--config NAME] [--events] --summary | --emit map|netmap
       xumi project MANIFEST [--config NAME] [--events] --verify-map MAP [--verify-sv FILE] [--verify-v FILE]
                     [--verify-rtlil FILE] [--verify-gates FILE]
--plan resolves one locked input snapshot and lists output kinds without running tests.
--summary checks every test without emitting RTL unless paired with --map.
--map creates FILE plus FILE.map.json after all tests pass. Both files must be new.
Plan, summary, maps and verification also accept --locked and --extension DIR.
Inspect local inputs or build packages and replay all declared tests.
--matrix compares each [[config]] to the first after checking the selected tests.
--config selects one named configuration (also available with --inputs).
Set [implementation] opt in the project or override implementation.opt in
a named configuration. --plan shows the selected physical profile and origin.
A dependency or existing lock requires a matching lock. --write-lock replaces
it only after a full successful build. --cache selects a trusted local directory.
--events supplies explicit clock levels for every test in this build.";

impl Options {
    fn parse(mut args: impl Iterator<Item = String>) -> Result<Self> {
        let mut opts = Self {
            print_notices: true,
            ..Self::default()
        };
        while let Some(arg) = args.next() {
            let mut take = || {
                args.next()
                    .ok_or_else(|| Error::new("E_REQUEST", format!("missing value for {arg}")))
            };
            match arg.as_str() {
                "--inputs" => opts.inputs = true,
                "--plan" if !opts.plan => opts.plan = true,
                "--summary" if !opts.summary => opts.summary = true,
                "--map" if !opts.map => opts.map = true,
                "-o" | "--output" if opts.output.is_none() => opts.output = Some(take()?),
                "--verify-map" | "--verify-sv" | "--verify-v" | "--verify-rtlil"
                | "--verify-gates" => {
                    let kind = arg.trim_start_matches("--verify-");
                    if opts.verify.insert(kind.to_owned(), take()?).is_some() {
                        return Err(Error::new("E_REQUEST", format!("specify {arg} only once")));
                    }
                }
                "--matrix" if !opts.matrix => opts.matrix = true,
                "--config" if opts.config.is_none() => opts.config = Some(take()?),
                "--extension" => opts.extensions.push(take()?.into()),
                "--cache" if opts.cache.is_none() => opts.cache = Some(take()?.into()),
                "--unit" if opts.unit.is_none() => opts.unit = Some(take()?),
                "--events" => opts.events = true,
                "--locked" => opts.locked = true,
                "--write-lock" => opts.write_lock = true,
                "--emit" if opts.emit.is_none() => {
                    let emit = take()?;
                    if !EMITS.contains(&emit.as_str())
                        && !matches!(emit.as_str(), "rtlil" | "gates" | "map" | "netmap")
                    {
                        return Err(Error::new("E_REQUEST", format!("unknown --emit {emit}")));
                    }
                    opts.emit = Some(emit);
                }
                s if !s.starts_with('-') && opts.manifest.as_os_str().is_empty() => {
                    opts.manifest = s.into()
                }
                _ => {
                    return Err(Error::new(
                        "E_REQUEST",
                        format!("unexpected project argument {arg}"),
                    ))
                }
            }
        }
        if opts.manifest.as_os_str().is_empty() {
            return Err(Error::new("E_REQUEST", "expected project manifest"));
        }
        if opts.delivery() {
            opts.validate_delivery()?;
        }
        if opts.matrix && (opts.config.is_some() || opts.emit.is_some() || opts.inputs)
            || (opts.config.is_some() || opts.matrix) && opts.unit.is_some()
        {
            return Err(Error::new("E_REQUEST","select --matrix, --config NAME or --unit NAME; --emit and --inputs require one selection"));
        }
        if opts.write_lock
            && (opts.locked || opts.unit.is_some() || opts.matrix || opts.config.is_some())
        {
            return Err(Error::new(
                "E_LOCK",
                "--write-lock needs a complete unlocked build",
            ));
        }
        if opts.inputs
            && (opts.events
                || opts.cache.is_some()
                || opts.write_lock
                || opts.unit.is_some()
                || opts.emit.is_some())
        {
            return Err(Error::new(
                "E_REQUEST",
                "--inputs only accepts --config, --locked and --extension",
            ));
        }
        Ok(opts)
    }
}

fn check_lock(ws: &Workspace, opts: &Options) -> Result<(Value, Value)> {
    let root = ws.root();
    let lockfile = root.manifest.with_extension("lock");
    let check = opts.locked
        || !opts.inputs
            && !opts.write_lock
            && (!root.dependencies.is_empty()
                || lockfile
                    .try_exists()
                    .map_err(|e| Error::at("E_LOCK", &lockfile, e))?);
    let all = ws.closure(root);
    let inputs = all.records(false);
    let lock = all.lock(&inputs);
    if check {
        manifest::verify(&lockfile, &lock)?;
    }
    Ok((inputs, lock))
}

fn execute(opts: Options) -> Result<Value> {
    if opts.delivery() {
        return delivery::execute(&opts, &mut xumi::project::Project::default());
    }
    let manifest = manifest::Root::read(&opts.manifest)?;
    if opts.matrix {
        return matrix::run(&manifest, &opts);
    }
    execute_one(&manifest, &opts)
}

fn execute_one(manifest: &manifest::Root, opts: &Options) -> Result<Value> {
    let ws = Workspace::configured(manifest, &opts.extensions, opts.config.as_deref())?;
    let (inputs, lock) = check_lock(&ws, opts)?;
    let root = ws.root();
    let lockfile = root.manifest.with_extension("lock");
    let all = ws.closure(root);
    if opts.inputs {
        let mut report =
            json!({"status":"not_run","inputs":inputs,"lock":lock,"design":all.design()});
        ws.report_implementation(&mut report);
        return Ok(report);
    }
    if opts.write_lock && ws.hashes.contains_key(&lockfile) {
        return Err(Error::at("E_LOCK", &lockfile, "cannot replace an input"));
    }
    let selected = match &opts.unit {
        Some(name) => ws
            .units
            .get(name)
            .ok_or_else(|| Error::new("E_PACKAGE", format!("unknown unit {name}")))?,
        None => root,
    };
    let mut batch = build::Session::new()?;
    let mut report = batch.build(&ws.closure(selected), opts)?;
    batch.finish(
        opts,
        opts.write_lock
            .then_some((lockfile.as_path(), &lock, "E_LOCK")),
    )?;
    if opts.emit.is_none() {
        if selected.name == root.name {
            ws.report_implementation(&mut report);
        }
        report["design"] = ws.closure(selected).design();
        report["inputs"] = inputs;
        report["lock"] = lock;
    }
    Ok(report)
}

pub(crate) fn inputs(manifest: &Path, locked: bool) -> std::result::Result<Value, String> {
    execute(Options {
        manifest: manifest.into(),
        inputs: true,
        locked,
        ..Options::default()
    })
    .map_err(|e| e.0.to_string())
}

pub(crate) fn run(args: impl Iterator<Item = String>) -> std::result::Result<ExitCode, String> {
    let args: Vec<_> = args.collect();
    if args.iter().any(|s| s == "--help" || s == "-h") {
        println!("{HELP}");
        return Ok(ExitCode::SUCCESS);
    }
    let reply = Options::parse(args.into_iter())
        .and_then(execute)
        .map_err(|e| e.0.to_string());
    match reply {
        Ok(Value::String(text)) => print!("{text}"),
        Ok(value) => println!("{value:#}"),
        Err(error) => {
            eprintln!("{error}");
            return Ok(ExitCode::FAILURE);
        }
    }
    Ok(ExitCode::SUCCESS)
}

/// Recheck an editor or assist overlay against the on-disk package graph.
pub(crate) fn check_boundaries(manifest: &Path, ir: &Value) -> std::result::Result<(), String> {
    check_configured_boundaries(manifest, None, ir)
}

pub(crate) fn check_configured_boundaries(
    manifest: &Path,
    config: Option<&str>,
    ir: &Value,
) -> std::result::Result<(), String> {
    manifest::Root::read(manifest)
        .and_then(|root| Workspace::configured(&root, &[], config))
        .and_then(|ws| boundaries::check(&ws.closure(ws.root()), ir))
        .map_err(|e| e.0.to_string())
}

/// Do not resolve imports before overlays are applied, or fixable edits
/// such as a currently unbound logical key would prevent opening the editor.
pub(crate) fn editor_design(
    manifest: &Path,
    config: Option<&str>,
) -> std::result::Result<Value, String> {
    manifest::editor_design(manifest, config).map_err(|e| e.0.to_string())
}

/// Run the same lock, build and test checks for downstream native tools.
pub(crate) fn build(manifest: &Path, events: bool) -> std::result::Result<Value, String> {
    execute(Options {
        manifest: manifest.to_owned(),
        events,
        ..Options::default()
    })
    .map_err(|e| e.0.to_string())
}

/// A relocatable migration must include every reachable configuration,
/// including roots or local implementations not selected by default.
pub(crate) fn locked_configurations(
    manifest: &Path,
    events: bool,
) -> std::result::Result<BTreeMap<String, Value>, String> {
    let root = manifest::Root::read(manifest).map_err(|e| e.0.to_string())?;
    root.names()
        .map(|name| {
            let opts = Options {
                manifest: manifest.to_owned(),
                config: Some(name.to_owned()),
                locked: true,
                events,
                ..Options::default()
            };
            execute_one(&root, &opts)
                .map(|report| (name.to_owned(), report))
                .map_err(|e| e.with("config", name).0.to_string())
        })
        .collect()
}

/// Resolve explicitly selected timing packages using the project lock schema.
pub(crate) fn target_lock(
    manifest: &Path,
    selection: &BTreeMap<String, String>,
) -> std::result::Result<Value, String> {
    targets::resolve(manifest, selection)
        .map(|target| target.lock)
        .map_err(|e| e.0.to_string())
}
