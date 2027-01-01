mod catalog;
mod commands;
mod diff;
mod extensions;
mod session;
mod vectors;
use serde_json::{json, Value};
use session::{images, libraries};
use std::collections::{BTreeMap, BTreeSet};
use std::env;
use std::fs;
use std::io::{self, Write};
use std::num::NonZeroUsize;
use std::path::{Component, Path, PathBuf};
use std::process::ExitCode;
use xumi::project::{Build, Project};
use xumi::SavedMap;

const USAGE: &str =
    "Usage: xumi FILE [OPTIONS] [--emit sv|v|rtlil|gates|ir|verification|signature|timing|map|netmap|sources|source-graph|extension-lock|binding] [--sim-rtl] [--no-source-comments] [-o FILE]
       xumi FILE [OPTIONS] [--emit sv|v] --map -o FILE [--sim-rtl] [--no-source-comments]
       xumi catalog list|show|check|select [--catalog FILE] [--library KEY=FILE] [--json]
       xumi diff OLD NEW [--json] [OPTIONS] [--old OPTIONS] [--new OPTIONS]
       xumi FILE [OPTIONS] --verify-map MAP.json [--verify-sv FILE.sv] [--verify-v FILE.v]
                [--verify-rtlil FILE.il] [--verify-gates FILE.gates.il]
                [--sim-rtl] [--no-source-comments]
       xumi FILE [OPTIONS] --sim VECTORS.jsonl [--verify | --probe TOP.PATH] [--engine interpreter|orc] [--batch-size N]
       xumi FILE [OPTIONS] --events EVENTS.jsonl [--verify | --probe TOP.PATH] [--known-bits] [--engine interpreter|orc] [--batch-size N]
       xumi FILE [--lib FILE]... [--library KEY=FILE]... [--library-root DIR]... [--timing FILE.xumt]... [--image NAME=FILE]... --session
       xumi --session-v1
       xumi --replay-bundle FILE [--verify-files]
       xumi --extension DIR ... --emit extension-lock [-o FILE]
OPTIONS: [--extension DIR]... [--extension-lock FILE] [--device ID] [--select PACKAGE.BINDING]... [-P NAME=VALUE]... [--lib FILE]... [--library KEY=FILE]... [--library-root DIR]... [--timing FILE.xumt]... [--image NAME=FILE]...
import Blocks from \"lib/blocks.xum\" loads a Xumi library relative to the importing source.
--extension DIR reads DIR/package.toml and its explicit dependencies as data.
--extension-lock FILE checks the complete package closure before compilation.
--device ID binds physical leaves in sv or v. Use --select PACKAGE.BINDING to
disambiguate, --emit binding for pin and clock provenance. --sim and --events
validate requested bindings but run Xumi models, never external HDL or scripts.
In --session-v1 use extensions and optional extension_lock. Package inputs
are incompatible with capture. Physical output requires a one-shot command.
--library common.math=lib/math.xum binds import common.math or import common.math as M.
Keys are dot-separated ASCII identifiers. Entry paths are relative to the working directory
or absolute. Only imported entries are read. No implicit directory search is performed.
--library-root DIR checks DIR/common/math.xum for common.math. Repeat for more
roots. Ambiguous keys fail. An explicit --library for the key overrides roots.
--emit sources lists module and library headers and hashes without elaborating a design.
--emit source-graph also lists relative import edges and each member's owning index.
--image binds init NAME to one hex word per line, in address order.
Module values accept -P N=0 (nat), -P W=1 (pos) and -P ENABLE=true (bool).
Use JSON booleans for bool overrides.
Use images in session-v1 requests, e.g. {\"images\":{\"CODE\":\"program.hex\"}}.
--emit map traces both RTL dialects. --emit netmap adds word and gate RTLIL.
--map -o FILE writes one RTL dialect (sv by default, or --emit v) and its own
FILE.map.json. Both files must be new. Check with --verify-map and --verify-sv or --verify-v.
--emit verification prints the checked verification IR separately from the hardware.
--verify runs in-design properties on input-only vectors, writing one JSON report.
--probe adds a signal to the replay outputs; repeat for multiple full instance paths.
--verify-map checks a saved map against the current project and options.
--verify-sv, --verify-v, --verify-rtlil and --verify-gates also compare files.
--session-v1 reads one complete request per line, e.g.
  {\"version\":1,\"top\":\"Top.xum\",\"libs\":[],\"timing\":[],\"params\":{},\"emit\":[\"ir\",\"sv\",\"v\",\"timing\"],\"sim\":\"test.jsonl\"}
Use libraries for logical imports, e.g. {\"libraries\":{\"common.math\":\"lib/math.xum\"}}.
Use library_roots for explicit source roots, e.g. {\"library_roots\":[\"libs\"]}.
Only version and top are required. Use events instead of sim for explicit clock levels.
edit_history=true keeps one undo point with sim or events and reports plan and input reuse in edit.
incremental=true also reuses unchanged specialization instructions; see edit.fragments.
stream_trace=true writes the trace array first with sim or events. Wait for the complete line.
overlays maps source paths to unsaved Xumi text and cannot be used with capture.
For a project set top to the manifest and project={\"config\":\"wide\",\"plan\":true}.
Replace plan with summary for checked tests; use project.events=true for clock levels.
Use review={\"plan\":\"review.json\"} for a resident assist snapshot. To preview edits
send its snapshot token as review.baseline along with absolute-path overlays.
capture=true embeds source, timing, image and stimulus files on failure. seed records a u64.
--replay-bundle reads a saved bundle object without the project. --verify-files also
checks the current inputs against the snapshot. Exit 0 means the failure reproduced.
--session accepts one JSON object per line with optional params, emit (default check)
and no_source_comments. Each request replaces the complete parameter override set.
Legal parameters outside @verified coverage produce N_UNVERIFIED_PARAMS on success.
Notices go to stderr, or to a nonempty notices array in either session protocol.
--timing adds explicit constraints to any mode. --emit timing prints L0 clock checks as JSON.
For simulation, use - for stdin. Each JSON line has inputs and optional expect.
The default engine is interpreter. orc requires an llvm-orc build.
Use --events for multiple clocks, asynchronous resets and partial unknowns.
--batch-size N groups up to N results per write (default 1). A full buffer,
EOF or a failing input flushes earlier results. Use 1 for request/reply.
--sim assumes one active edge and allows before. --events requires all clock levels
and allows null for unknown outputs. --known-bits reports per-bit knowledge with --events. --sim-rtl allows behavioral dual-edge RTL.";

// Canonical paths alone do not catch multiple hard links to one input.
#[cfg(unix)]
fn file_id(path: impl AsRef<Path>) -> io::Result<(u64, u64)> {
    use std::os::unix::fs::MetadataExt;
    let file = fs::metadata(path)?;
    Ok((file.dev(), file.ino()))
}

#[cfg(not(unix))]
fn file_id(path: impl AsRef<Path>) -> io::Result<std::path::PathBuf> {
    fs::canonicalize(path)
}

// Match the lexical paths used by import resolution. std::path::absolute
// preserves ".." on Unix and a new editor buffer may not exist on disk.
fn source_key(path: &Path) -> PathBuf {
    debug_assert!(path.is_absolute());
    let mut key = PathBuf::new();
    for part in path.components() {
        if part == Component::ParentDir {
            key.pop();
        } else {
            key.push(part);
        }
    }
    key
}

// A V1 editor buffer or an unused binding can precede the physical file.
fn source_id(path: &Path) -> impl Ord {
    file_id(path).map_err(|_| {
        std::path::absolute(path)
            .map(|p| source_key(&p))
            .unwrap_or_else(|_| path.into())
    })
}

// The first import seeds the guard with the explicit sources. Stop physical
// aliases before recursively reading through a directory symlink. Preserve
// logical names for source maps and standalone bundles.
fn import_guard<'a>(
    mut explicit: impl Iterator<Item = &'a String> + 'a,
) -> impl FnMut(&str) -> Result<(), String> + 'a {
    let mut seen = BTreeMap::new();
    move |path| {
        let mut insert = |path: &str| {
            if let Some(first) = seen.insert(source_id(Path::new(path)), path.to_owned()) {
                return Err(format!(
                    "source {path:?} aliases {first:?} in library graph"
                ));
            }
            Ok(())
        };
        explicit.by_ref().try_for_each(|p| insert(p))?;
        insert(path)
    }
}

// A graph can also be supplied entirely by explicit inputs or a bundle.
fn check_source_aliases(sources: &BTreeMap<String, String>) -> Result<(), String> {
    if sources.len() < 2 || !xumi::project::has_imports(sources) {
        return Ok(());
    }
    let mut check = import_guard(std::iter::empty());
    sources.keys().try_for_each(|path| check(path))
}

#[derive(Default)]
struct Observation {
    verify: bool,
    probes: Vec<String>,
}

struct Files {
    top: String,
    libs: Vec<String>,
    libraries: libraries::Paths,
    library_roots: Vec<String>,
    extensions: Option<extensions::Registry>,
    output: Option<String>,
    timing: BTreeSet<String>,
    images: images::Paths,
}

fn containing_dir(path: &Path) -> &Path {
    path.parent()
        .filter(|dir| !dir.as_os_str().is_empty())
        .unwrap_or(Path::new("."))
}

// Creating the first missing component of a probed path can turn an absent
// alternative into either a second index or a NotADirectory error. The first
// unresolved entry can itself be a symlink whose target is missing elsewhere.
fn protect_candidate(candidate: &str, dest: &str) -> Result<(), String> {
    let mut entry = PathBuf::from(candidate);
    let io_error = |e| format!("{candidate}: E_IO: {e}");
    loop {
        let parent = containing_dir(&entry);
        if !parent.try_exists().map_err(io_error)? {
            entry.pop();
            continue;
        }
        match fs::read_link(&entry) {
            Ok(target) => entry = parent.join(target),
            Err(e) if e.kind() == io::ErrorKind::NotFound => break,
            Err(e) => return Err(io_error(e)),
        }
    }

    // Resolve the actual output directory: lexical `..` can cross symlinks.
    let output = Path::new(dest);
    if entry.file_name() == output.file_name()
        && file_id(containing_dir(&entry)).map_err(io_error)?
            == file_id(containing_dir(output)).map_err(|e| format!("{dest}: {e}"))?
    {
        return Err(if entry == Path::new(candidate) {
            format!("output would create library candidate {candidate}")
        } else {
            format!("output {dest} would block library candidate {candidate}")
        });
    }
    Ok(())
}

fn read_source(path: &str) -> Result<String, String> {
    fs::read_to_string(path).map_err(|e| format!("{path}: E_IO: {e}"))
}

type Members = BTreeMap<String, String>;
type Loaded<'a> = (libraries::Paths, libraries::Selection<'a>, Members);

impl Files {
    fn diagnostic(&self, e: xumi::Error) -> String {
        let path = images::source(&self.images, &self.top, &e);
        format!(
            "{path}:{}:{}: {}: {} (end column {})",
            e.at.line, e.at.column, e.code, e.message, e.at.end_column
        )
    }

    fn sources(&self) -> impl Iterator<Item = &String> {
        std::iter::once(&self.top).chain(&self.libs)
    }

    fn load(&self) -> Result<Loaded<'_>, String> {
        self.load_with_overlay(None, None)
    }

    fn load_with_overlay(
        &self,
        top_text: Option<&str>,
        sidecar: Option<&str>,
    ) -> Result<Loaded<'_>, String> {
        let mut sources = BTreeMap::new();
        let top = match top_text {
            Some(text) => text.to_owned(),
            None => read_source(&self.top)?,
        };
        sources.insert(self.top.clone(), top);
        for path in &self.libs {
            if sources.insert(path.clone(), read_source(path)?).is_some() {
                return Err(format!("{path}: E_MODULE: duplicate source"));
            }
        }
        let mut check = import_guard(self.sources());
        let selection = libraries::Selection::load(
            &mut sources,
            &self.libraries,
            &self.library_roots,
            |path, caller, at| {
                libraries::probe(path)
                    .map_err(|e| format!("{caller}:{}:{}: E_IO: {path}: {e}", at.line, at.column))
            },
            |path, caller, at| {
                check(path).map_err(|e| format!("E_LIBRARY: {e}"))?;
                read_source(path).map_err(|e| format!("{caller}:{}:{}: {e}", at.line, at.column))
            },
        )?;
        if sources.len() == 1 + self.libs.len() {
            check_source_aliases(&sources).map_err(|e| format!("E_LIBRARY: {e}"))?;
        }
        if let Some(e) = &selection.error {
            return Err(self.diagnostic(e.clone()));
        }
        for dest in self.output.as_deref().into_iter().chain(sidecar) {
            for (path, present) in &selection.candidates {
                if !present {
                    protect_candidate(path, dest)?;
                }
            }
        }
        let members = match &self.extensions {
            None => Members::new(),
            Some(packages) => {
                let graph = selection
                    .inventory(&sources, "source-graph")
                    .map_err(|e| self.diagnostic(e))?;
                packages.validate(&graph)?
            }
        };
        Ok((sources, selection, members))
    }

    fn build<'a>(
        &'a self,
        project: &mut Project,
        params: &xumi::Parameters,
        other_inputs: impl Iterator<Item = &'a String>,
    ) -> Result<(Build, Members), String> {
        self.build_with_overlay(project, params, other_inputs, None, None)
    }

    /// Resolve imports relative to the intended source, without publishing
    /// generated Xumi until it has passed the caller's checks.
    fn build_with_overlay<'a>(
        &'a self,
        project: &mut Project,
        params: &xumi::Parameters,
        other_inputs: impl Iterator<Item = &'a String>,
        top_text: Option<&str>,
        sidecar: Option<&str>,
    ) -> Result<(Build, Members), String> {
        images::distinct(
            &self.images,
            self.sources().chain(&self.timing).chain(other_inputs),
        )
        .map_err(|e| format!("E_IMAGE: {e}"))?;
        let (sources, selection, members) = self.load_with_overlay(top_text, sidecar)?;
        if sources.len() > 1 + self.libs.len() {
            images::distinct(&self.images, sources.keys()).map_err(|e| format!("E_IMAGE: {e}"))?;
        }
        let mut selected = BTreeMap::new();
        for file in &self.timing {
            let invalid = |e| format!("{file}: E_TIMING_FILE: {e}");
            let key = fs::canonicalize(file).map_err(invalid)?;
            if let std::collections::btree_map::Entry::Vacant(entry) = selected.entry(key) {
                let contents = fs::read_to_string(file).map_err(invalid)?;
                entry.insert((file.as_str(), contents));
            }
        }
        let files: Vec<_> = selected
            .values()
            .map(|(file, text)| (*file, text.as_str()))
            .collect();
        let images = self
            .images
            .iter()
            .map(|(name, file)| read_source(file).map(|text| (name.clone(), text)))
            .collect::<Result<_, _>>()?;
        project
            .build_configured(
                &sources,
                &self.top,
                params,
                &files,
                &images,
                &selection.bindings,
            )
            .map(|build| (build, members))
            .map_err(|e| self.diagnostic(e))
    }

    fn artifact(
        single_file: bool,
        build: &Build,
        target: &str,
        comments: bool,
        simulation: bool,
    ) -> xumi::Result<Value> {
        let root = build.root();
        Ok(match target {
            "ir" if single_file && build.source_files().nth(1).is_none() => root.dump(),
            "ir" => build.dump(),
            "signature" => build.signature(),
            "timing" => build.timing_json(),
            "verification" => build.verification_ir(),
            "map" => build.rtl_map(comments, simulation)?,
            "netmap" => build.netmap(comments)?,
            _ => Value::String(build.rtl(target, comments, simulation)?),
        })
    }

    fn verify(
        &self,
        build: &Build,
        map: &str,
        rtl: &BTreeMap<String, String>,
        comments: bool,
        simulation: bool,
    ) -> Result<Value, String> {
        let saved = SavedMap::parse(&read_source(map)?)
            .map_err(|e| format!("{map}: E_STALE_MAP: invalid JSON: {e}"))?;
        let direct = saved.direct();
        if direct && simulation {
            return Err("--sim-rtl does not apply to netmap".into());
        }
        if !direct && (rtl.contains_key("rtlil") || rtl.contains_key("gates")) {
            return Err(format!(
                "{map}: E_STALE_MAP: direct netlists require --emit netmap"
            ));
        }
        let targets: Vec<_> = rtl.keys().map(String::as_str).collect();
        let mut texts = saved
            .verify_with_outputs(build, comments, simulation, &targets)
            .map_err(|e| self.diagnostic(e))?;
        let mut verified = vec!["map"];
        for (target, path) in rtl {
            let expected = texts.remove(target).expect("verified output");
            verify_rtl(target, path, expected.as_bytes())?;
            verified.push(target);
        }
        Ok(json!({"ok":true, "top":build.top, "verified":verified}))
    }

    fn replay(
        &self,
        build: &Build,
        orc: bool,
        (events, file): (bool, String),
        known_bits: bool,
        batch: NonZeroUsize,
        observation: Observation,
    ) -> Result<ExitCode, String> {
        let (reader, interactive): (Box<dyn io::BufRead>, bool) = if file == "-" {
            (Box::new(io::stdin().lock()), true)
        } else {
            let input = fs::File::open(&file).map_err(|e| format!("{file}: {e}"))?;
            // A named pipe may wait for the previous result before writing.
            let interactive = orc && !input.metadata().is_ok_and(|m| m.is_file());
            (Box::new(io::BufReader::new(input)), interactive)
        };
        if observation.verify {
            let report =
                vectors::verify(build, reader, events, orc).map_err(|e| self.diagnostic(e))?;
            let code = match report["status"].as_str() {
                Some("failed" | "assumption_failed") => ExitCode::FAILURE,
                Some("unknown" | "truncated") => ExitCode::from(2),
                _ => ExitCode::SUCCESS,
            };
            writeln!(io::stdout().lock(), "{report}").map_err(|e| format!("E_IO: {e}"))?;
            return Ok(code);
        }
        let probed = if observation.probes.is_empty() {
            None
        } else {
            Some(
                build
                    .probed_simulation_plan(&observation.probes)
                    .map_err(|e| self.diagnostic(e))?,
            )
        };
        let mut stdout = vectors::Trace::new(io::stdout().lock(), batch);
        if orc || events {
            let plan = match &probed {
                Some(plan) => plan,
                None => build.simulation_plan().map_err(|e| self.diagnostic(e))?,
            };
            if events {
                let sim = if orc {
                    vectors::orc_events(plan)
                } else {
                    plan.event_interpreter()
                }
                .map_err(|e| self.diagnostic(e))?;
                if known_bits {
                    vectors::events_known(plan.design(), sim, reader, &mut stdout)
                } else {
                    vectors::replay_events::<false>(
                        plan.design(),
                        sim,
                        reader,
                        &mut stdout,
                        vectors::Expectations::Check,
                    )
                }
            } else {
                vectors::orc::<false>(plan, reader, &mut stdout, interactive)
            }
        } else {
            let root = &build.root().design;
            let expanded;
            let graph = if let Some(plan) = &probed {
                plan.design()
            } else if root.instances.is_empty() {
                root
            } else {
                expanded = build.simulation_design().map_err(|e| self.diagnostic(e))?;
                &expanded
            };
            vectors::run(graph, reader, &mut stdout)
        }
        .map_err(|e| self.diagnostic(e))?;
        Ok(ExitCode::SUCCESS)
    }
}

// Coordinates count bytes from one. A truncated or extended file diverges at
// the end of the shorter prefix, including a missing final newline.
fn verify_rtl(target: &str, path: &str, expected: &[u8]) -> Result<(), String> {
    let actual = fs::read(path).map_err(|e| format!("{path}: E_IO: {e}"))?;
    compare_rtl(target, path, &actual, expected)
}

fn compare_rtl(target: &str, path: &str, actual: &[u8], expected: &[u8]) -> Result<(), String> {
    if actual == expected {
        return Ok(());
    }
    let offset = actual
        .iter()
        .zip(expected)
        .take_while(|(a, b)| a == b)
        .count();
    let prefix = &actual[..offset];
    let line = prefix.iter().filter(|&&b| b == b'\n').count() + 1;
    let column = prefix.rsplit(|&b| b == b'\n').next().unwrap().len() + 1;
    let byte = |data: &[u8]| {
        data.get(offset)
            .map_or_else(|| "EOF".to_string(), |b| format!("0x{b:02x}"))
    };
    Err(format!(
        "{path}:{line}:{column}: E_STALE_RTL: {target} expected {}, found {}",
        byte(expected),
        byte(actual)
    ))
}

/// The elaboration options accepted by both one-shot compilation and each
/// side of a diff. Operation-specific output and simulation flags stay separate.
#[derive(Default, Clone)]
struct DesignArgs {
    params: xumi::Parameters,
    timing: BTreeSet<String>,
    libs: Vec<String>,
    libraries: libraries::Paths,
    library_roots: Vec<String>,
    package_dirs: Vec<String>,
    lock_file: Option<String>,
    images: images::Paths,
}

impl DesignArgs {
    // Tools elaborate one snapshot. Multi-design comparisons retain the file
    // context so each diagnostic can be attributed to the right input.
    fn snapshot(self, top: String) -> Result<(Files, Build), String> {
        self.snapshot_outputs(top, None, None)
    }

    fn snapshot_outputs(
        self,
        top: String,
        output: Option<&str>,
        sidecar: Option<&str>,
    ) -> Result<(Files, Build), String> {
        self.snapshot_in(top, output, sidecar, &mut Project::default())
    }

    fn snapshot_in(
        mut self,
        top: String,
        output: Option<&str>,
        sidecar: Option<&str>,
        project: &mut Project,
    ) -> Result<(Files, Build), String> {
        let extensions = extensions::load(&self.package_dirs, &mut self.libraries)?;
        if let Some(registry) = &extensions {
            registry.check_sources(std::iter::once(&top).chain(&self.libs))?;
            if let Some(lock) = &self.lock_file {
                registry.check_lock(lock)?;
            }
        } else if self.lock_file.is_some() {
            return Err("E_EXTENSION: expected --extension DIR".into());
        }
        self.libs.sort();
        let files = Files {
            top,
            libs: self.libs,
            libraries: self.libraries,
            library_roots: self.library_roots,
            timing: self.timing,
            images: self.images,
            extensions,
            output: output.map(str::to_owned),
        };
        let (build, _) =
            files.build_with_overlay(project, &self.params, std::iter::empty(), None, sidecar)?;
        Ok((files, build))
    }

    fn elaborate(self, top: String) -> Result<Build, String> {
        let (_, build) = self.snapshot(top)?;
        for notice in build.notices() {
            eprintln!("{notice}");
        }
        Ok(build)
    }

    fn option(
        &mut self,
        arg: &str,
        mut take: impl FnMut() -> Result<String, String>,
    ) -> Result<bool, String> {
        let Self {
            params,
            timing,
            libs,
            libraries,
            library_roots,
            package_dirs,
            lock_file,
            images,
        } = self;
        match arg {
            "--lib" => libs.push(take()?),
            "--extension" => package_dirs.push(take()?),
            "--extension-lock" if lock_file.is_none() => *lock_file = Some(take()?),
            "--library-root" => {
                let path = take().map_err(|e| format!("E_LIBRARY: {e}"))?;
                libraries::validate_root(&path).map_err(|e| format!("E_LIBRARY: {e}"))?;
                library_roots.push(path);
            }
            "--library" => {
                let item = take().map_err(|e| format!("E_LIBRARY: {e}"))?;
                let (key, path) = item
                    .split_once('=')
                    .ok_or("E_LIBRARY: expected KEY=FILE after --library")?;
                libraries::add(libraries, key, path).map_err(|e| format!("E_LIBRARY: {e}"))?;
            }
            "--image" => {
                let item = take()?;
                let (name, path) = item
                    .split_once('=')
                    .ok_or("E_IMAGE: expected NAME=FILE after --image")?;
                images::add(images, name, path).map_err(|e| format!("E_IMAGE: {e}"))?;
            }
            "--timing" => {
                timing.insert(take()?);
            }
            "-P" => {
                let item = take()?;
                let (name, raw) = item.split_once('=').ok_or("expected NAME=VALUE after -P")?;
                if name.is_empty() || params.contains_key(name) {
                    return Err(format!("E_PARAM: invalid or duplicate parameter {name}"));
                }
                if !matches!(raw, "true" | "false")
                    && raw
                        .split('_')
                        .any(|piece| piece.is_empty() || !piece.bytes().all(|b| b.is_ascii_digit()))
                {
                    return Err(format!(
                        "E_PARAM: expected natural number or bool for {name}, got {raw}"
                    ));
                }
                let value = raw
                    .replace('_', "")
                    .parse::<xumi::Parameter>()
                    .map_err(|e| e.to_string())?;
                params.insert(name.to_owned(), value);
            }
            _ => return Ok(false),
        }
        Ok(true)
    }
}

fn run() -> Result<ExitCode, String> {
    let mut args = env::args().skip(1).peekable();
    // Files named after subcommands remain valid positional inputs.
    if let Some(command) = args.peek() {
        if let Some(handler) = commands::lookup(command) {
            let dispatch = env::args().nth(2).map_or_else(
                || !Path::new(command).is_file(),
                |next| {
                    !Path::new(command).is_file()
                        || !next.starts_with('-')
                        || matches!(next.as_str(), "--help" | "-h")
                },
            );
            if dispatch {
                return handler(env::args().skip(2));
            }
        }
    }
    if args.peek().is_some_and(|a| a == "--session-v1") {
        if args.count() != 1 {
            return Err("--session-v1 takes all inputs from JSONL requests".into());
        }
        return session::v1::run().map_err(|e| format!("E_IO: {e}"));
    }
    if args.peek().is_some_and(|a| a == "--replay-bundle") {
        args.next();
        let file = args.next().ok_or("missing file after --replay-bundle")?;
        let verify = match args.next().as_deref() {
            None => false,
            Some("--verify-files") if args.next().is_none() => true,
            _ => return Err("expected --replay-bundle FILE [--verify-files]".into()),
        };
        return session::v1::replay(&file, verify).map_err(|e| format!("E_IO: {e}"));
    }
    let mut source = None;
    let mut out = None;
    let mut repeated_output = false;
    let mut with_map = false;
    let mut target = None;
    let mut verify = BTreeMap::new();
    let mut observation = Observation::default();
    let mut vectors = None;
    let mut engine = None;
    let mut batch = None;
    let mut sim_rtl = false;
    let mut known_bits = false;
    let mut comments = true;
    let mut design = DesignArgs::default();
    let mut device = None;
    let mut selected = BTreeSet::new();
    let mut session = false;
    while let Some(arg) = args.next() {
        let mut take = || {
            args.next()
                .ok_or_else(|| format!("missing argument after {arg}"))
        };
        match arg.as_str() {
            "--help" | "-h" => {
                println!("{USAGE}");
                for (name, description, _) in commands::TOOLS {
                    println!("  {name:14} {description}");
                }
                return Ok(ExitCode::SUCCESS);
            }
            "--version" => {
                println!("xumi {}", env!("CARGO_PKG_VERSION"));
                return Ok(ExitCode::SUCCESS);
            }
            "-o" | "--output" => repeated_output = out.replace(take()?).is_some(),
            "--map" if !with_map => with_map = true,
            "--emit" if target.is_none() => target = Some(take()?),
            "--verify" if !observation.verify => observation.verify = true,
            "--probe" => observation.probes.push(take()?),
            "--verify-map" | "--verify-sv" | "--verify-v" | "--verify-rtlil" | "--verify-gates" => {
                let kind = arg.trim_start_matches("--verify-").to_owned();
                if verify.insert(kind, take()?).is_some() {
                    return Err(format!("specify {arg} only once"));
                }
            }
            "--device" if device.is_none() => device = Some(take()?),
            "--select" => {
                let name = take()?;
                if !selected.insert(name.clone()) {
                    return Err(format!("E_SELECT: duplicate --select {name}"));
                }
            }
            "--session" if !session => session = true,
            "--engine" => {
                if engine.is_some() {
                    return Err("specify --engine only once".into());
                }
                engine = Some(take()?);
            }
            "--batch-size" => {
                if batch.is_some() {
                    return Err("specify --batch-size only once".into());
                }
                let raw = take()?;
                batch = Some(
                    raw.parse::<NonZeroUsize>()
                        .ok()
                        .filter(|_| raw.bytes().all(|b| b.is_ascii_digit()))
                        .ok_or("--batch-size requires a positive decimal integer")?,
                );
            }
            "--sim" | "--events" => {
                if vectors.is_some() {
                    return Err("specify --sim or --events only once".into());
                }
                vectors = Some((arg == "--events", take()?));
            }
            "--known-bits" if !known_bits => known_bits = true,
            "--sim-rtl" => sim_rtl = true,
            "--no-source-comments" => comments = false,
            _ if design.option(&arg, take)? => (),
            _ if arg.starts_with('-') || source.is_some() => {
                return Err(format!("unexpected argument {arg}\n{USAGE}"))
            }
            _ => source = Some(arg),
        }
    }
    let DesignArgs {
        params,
        timing,
        mut libs,
        mut libraries,
        library_roots,
        package_dirs,
        lock_file,
        images,
    } = design;
    let sidecar = if with_map {
        if session
            || vectors.is_some()
            || device.is_some()
            || !verify.is_empty()
            || !matches!(target.as_deref(), None | Some("v" | "sv" | "rtl"))
        {
            return Err("--map requires a single logical RTL output (--emit sv or v)".into());
        }
        let dest = out
            .as_deref()
            .filter(|path| !repeated_output && !matches!(*path, "" | "-"))
            .ok_or("--map requires exactly one named output: -o FILE")?;
        Some(format!("{dest}.map.json"))
    } else {
        None
    };
    let orc = vectors::select_engine(engine.as_deref(), vectors.is_some())?;
    if (observation.verify || !observation.probes.is_empty()) && vectors.is_none() {
        return Err("--verify and --probe require --sim or --events".into());
    }
    if observation.verify && (!observation.probes.is_empty() || known_bits || batch.is_some()) {
        return Err(
            "--verify cannot be combined with --probe, --known-bits or --batch-size".into(),
        );
    }
    if known_bits && !matches!(&vectors, Some((true, _))) {
        return Err("--known-bits requires --events".into());
    }
    if batch.is_some() && vectors.is_none() {
        return Err("--batch-size requires --sim or --events".into());
    }
    if !verify.is_empty() {
        if !verify.contains_key("map") {
            return Err(
                "--verify-sv, --verify-v, --verify-rtlil and --verify-gates require --verify-map"
                    .into(),
            );
        }
        if target.is_some() || out.is_some() || vectors.is_some() || session {
            return Err(
                "--verify-map cannot be combined with --emit, -o, --sim, --events or --session"
                    .into(),
            );
        }
    }
    if device.is_some() {
        if package_dirs.is_empty()
            || sim_rtl
            || !verify.is_empty()
            || session
            || !matches!(
                target.as_deref(),
                None | Some("v" | "sv" | "rtl" | "binding")
            )
        {
            return Err("E_SELECT: --device requires --extension and a v, sv, binding, --sim or --events request".into());
        }
    } else if !selected.is_empty() || target.as_deref() == Some("binding") {
        return Err("E_SELECT: --select and --emit binding require --device".into());
    }
    let emit_lock = target.as_deref() == Some("extension-lock");
    if (lock_file.is_some() || emit_lock) && package_dirs.is_empty() {
        return Err("E_EXTENSION: expected --extension DIR".into());
    }
    if session && !package_dirs.is_empty() {
        return Err("E_EXTENSION: use --session-v1 with per-request extensions".into());
    }
    let explicit_libraries = !libraries.is_empty();
    let packages = extensions::load(&package_dirs, &mut libraries)?;
    if let Some(registry) = &packages {
        registry.check_sources(source.iter().chain(&libs))?;
        if let Some(lock) = &lock_file {
            registry.check_lock(lock)?;
            if out
                .iter()
                .chain(&sidecar)
                .any(|dest| source_id(Path::new(lock)) == source_id(Path::new(dest)))
            {
                return Err(format!("E_LOCK: output would overwrite input {lock}"));
            }
        }
        for dest in out.iter().chain(&sidecar) {
            registry.protect(dest)?;
        }
        if emit_lock && source.is_none() {
            if explicit_libraries
                || vectors.is_some()
                || !comments
                || sim_rtl
                || !params.is_empty()
                || !libs.is_empty()
                || !images.is_empty()
                || !timing.is_empty()
                || !library_roots.is_empty()
                || !verify.is_empty()
            {
                return Err(
                    "E_EXTENSION: standalone extension-lock accepts only package options and -o"
                        .into(),
                );
            }
            return deliver(registry.lock.clone(), out, std::iter::empty());
        }
    }
    libs.sort();
    let files = Files {
        top: source.ok_or(USAGE)?,
        libs,
        libraries,
        library_roots,
        extensions: packages,
        output: out.clone(),
        timing,
        images,
    };
    if session {
        if vectors.is_some()
            || target.is_some()
            || sim_rtl
            || !comments
            || out.is_some()
            || !params.is_empty()
        {
            return Err(
                "--session accepts only --lib, --library, --library-root, --timing and --image. Pass params and emit in each request"
                    .into(),
            );
        }
        return session::run(&files).map_err(|e| format!("E_IO: {e}"));
    }
    if vectors.is_some() && (target.is_some() || sim_rtl || !comments || out.is_some()) {
        return Err(
            "--sim and --events cannot be combined with --emit, --sim-rtl, --no-source-comments or -o".into(),
        );
    }
    let target = target.as_deref().unwrap_or("sv");
    if matches!(
        target,
        "ir" | "verification" | "signature" | "timing" | "netmap"
    ) && sim_rtl
    {
        return Err("--sim-rtl requires an RTL target".into());
    }
    if matches!(target, "ir" | "verification" | "signature" | "timing") && !comments {
        return Err("--no-source-comments requires an RTL target".into());
    }
    // Unused entries are deliberately absent from the loaded source graph.
    // Do not let -o overwrite them, or require them to exist to emit elsewhere.
    for dest in out
        .iter()
        .chain(&sidecar)
        .filter(|_| !files.libraries.is_empty())
    {
        let output = source_id(Path::new(dest));
        for input in files.libraries.values() {
            let path = std::path::absolute(input).map_err(|e| format!("{input}: {e}"))?;
            let key = source_key(&path);
            if source_id(&key) == output || (key != path && source_id(&path) == output) {
                return Err(format!("output would overwrite input {input}"));
            }
        }
    }
    if matches!(target, "sources" | "source-graph" | "extension-lock") {
        if sim_rtl
            || !comments
            || !params.is_empty()
            || !files.images.is_empty()
            || !files.timing.is_empty()
        {
            return Err(format!("--emit {target} accepts only source files and -o"));
        }
        let (sources, selection, _) = files.load()?;
        if emit_lock {
            let registry = files
                .extensions
                .as_ref()
                .ok_or("E_EXTENSION: expected --extension DIR")?;
            return deliver(
                registry.lock.clone(),
                out,
                sources.keys().map(String::as_str),
            );
        }
        let inventory = selection
            .inventory(&sources, target)
            .map_err(|e| files.diagnostic(e))?;
        return deliver(inventory, out, sources.keys().map(String::as_str));
    }
    let other_inputs = verify.values().chain(
        vectors
            .iter()
            .map(|(_, file)| file)
            .filter(|file| file.as_str() != "-"),
    );
    let (build, members) = files.build_with_overlay(
        &mut Project::default(),
        &params,
        other_inputs,
        None,
        sidecar.as_deref(),
    )?;
    // Wait for the complete operation, including the last vector or output write.
    let completed = |status| {
        for notice in build.notices() {
            eprintln!("{notice}");
        }
        status
    };
    if let Some(path) = sidecar {
        let target = if target == "rtl" { "sv" } else { target };
        let (rtl, map) = build
            .rtl_with_map(target, comments, sim_rtl)
            .map_err(|e| files.diagnostic(e))?;
        let dest = out.as_deref().expect("validated --map destination");
        let metadata = pretty_json(&map)?;
        publish_new([(dest, rtl.as_str()), (path.as_str(), metadata.as_str())])?;
        return Ok(completed(ExitCode::SUCCESS));
    }
    if let Some(map) = verify.remove("map") {
        let receipt = files.verify(&build, &map, &verify, comments, sim_rtl)?;
        writeln!(io::stdout().lock(), "{receipt}").map_err(|e| format!("E_IO: {e}"))?;
        return Ok(completed(ExitCode::SUCCESS));
    }
    let bound = if let Some(device) = device {
        let dialect = if vectors.is_some() {
            "simulate"
        } else if target == "rtl" {
            "sv"
        } else {
            target
        };
        let artifact = files.bind(&build, &members, &device, &selected, dialect, comments)?;
        if vectors.is_some() {
            eprintln!("xumi: checked bindings for {device}. Running Xumi behavior models. Physical verification not run.");
        }
        Some(artifact)
    } else {
        None
    };
    if let Some(mode) = vectors {
        return files
            .replay(
                &build,
                orc,
                mode,
                known_bits,
                batch.unwrap_or(NonZeroUsize::MIN),
                observation,
            )
            .map(completed);
    }
    let artifact = match bound {
        Some(value) => value,
        None if target == "netmap" => Value::String(
            build
                .netmap_text(comments)
                .map_err(|e| files.diagnostic(e))?,
        ),
        None => Files::artifact(files.libs.is_empty(), &build, target, comments, sim_rtl)
            .map_err(|e| files.diagnostic(e))?,
    };
    deliver(
        artifact,
        out,
        build
            .source_files()
            .map(|(path, _)| path)
            .chain(files.timing.iter().map(String::as_str))
            .chain(files.images.values().map(String::as_str)),
    )
    .map(completed)
}

fn pretty_json(value: &Value) -> Result<String, String> {
    let mut text = serde_json::to_string_pretty(value).map_err(|e| e.to_string())?;
    text.push('\n');
    Ok(text)
}

// Only remove files this invocation successfully created. Exclusive creation
// also rejects links to inputs and dangling symlinks without following them.
fn publish_new<'a>(products: impl IntoIterator<Item = (&'a str, &'a str)>) -> Result<(), String> {
    let mut created = Vec::new();
    for (path, data) in products {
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

fn deliver<'a>(
    artifact: Value,
    out: Option<String>,
    inputs: impl Iterator<Item = &'a str>,
) -> Result<ExitCode, String> {
    let code = match artifact {
        Value::String(rtl) => rtl.into_bytes(),
        json => pretty_json(&json)?.into_bytes(),
    };
    if let Some(dest) = out {
        if fs::exists(&dest).map_err(|e| format!("{dest}: {e}"))? {
            let output_id = file_id(&dest).map_err(|e| format!("{dest}: {e}"))?;
            for input in inputs {
                if file_id(input).map_err(|e| format!("{input}: {e}"))? == output_id {
                    return Err(format!("output would overwrite input {input}"));
                }
            }
            fs::write(&dest, code).map_err(|e| format!("{dest}: {e}"))?;
        } else {
            // Do not create a missing library candidate via a dangling symlink.
            fs::File::create_new(&dest)
                .and_then(|mut file| file.write_all(&code))
                .map_err(|e| format!("{dest}: {e}"))?;
        }
    } else {
        io::stdout().write_all(&code).map_err(|e| e.to_string())?;
    }
    Ok(ExitCode::SUCCESS)
}

fn main() -> ExitCode {
    match run() {
        Ok(code) => code,
        Err(message) => {
            eprintln!("{message}");
            ExitCode::FAILURE
        }
    }
}
