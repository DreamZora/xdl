//! Explicit target mapping. Build into a private stage and publish only after
//! source locks, structural checks and any requested event replay agree.
mod inspect;
mod profile;
pub(crate) mod tools;

use super::replay::{netlist::Netlist, replay, Replay};
use crate::{DesignArgs, Files};
use profile::Profile;
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};
use std::fs;
use std::path::{Path, PathBuf};
use std::process::ExitCode;
use tools::{command, digest, file_digest, read, version, Scratch};
use xdl::project::Project;

const HELP: &str =
    "Usage: xdl mapping SOURCE --target PROFILE.toml (--require product|ram ... | --logic)
                   --yosys FILE --abc FILE --out DIR [--check]
                   [-P NAME=VALUE] [--lib FILE] [--library KEY=FILE] [--library-root DIR]
                   [--image NAME=FILE]
                   [--replay CONTRACT --vectors EVENTS.jsonl --iverilog FILE --vvp FILE
                    [--model-root DIR] [--receipt FILE]]
Require one live mapped block per selected operation. --logic starts from direct gates.
Use trusted Yosys and its adjacent yosys-abc. --check rebuilds and compares all files.";

#[derive(Default)]
struct Request {
    source: String,
    design: DesignArgs,
    paths: BTreeMap<String, PathBuf>,
    required: BTreeSet<String>,
    check: bool,
}

impl Request {
    fn parse(mut args: impl Iterator<Item = String>) -> Result<Self, String> {
        let mut req = Self::default();
        let mut logic = false;
        while let Some(arg) = args.next() {
            let mut take = || {
                args.next()
                    .ok_or_else(|| format!("missing argument after {arg}"))
            };
            match arg.as_str() {
                "--check" if !req.check => req.check = true,
                "--logic" if !logic => logic = true,
                "--require" | "--r" | "--re" => {
                    let name = take()?;
                    if !matches!(name.as_str(), "product" | "ram")
                        || !req.required.insert(name.clone())
                    {
                        return Err(format!("unknown or duplicate requirement: {name}"));
                    }
                }
                "--target" | "--out" | "--yosys" | "--abc" | "--replay" | "--vectors"
                | "--model-root" | "--receipt" | "--iverilog" | "--vvp" => {
                    let path = take()?;
                    if path.is_empty() || req.paths.insert(arg.clone(), path.into()).is_some() {
                        return Err(format!("invalid or duplicate {arg}"));
                    }
                }
                "--lib" | "--library" | "--library-root" | "--image" | "-P" => {
                    req.design.option(&arg, take)?;
                }
                _ if !arg.starts_with('-') && req.source.is_empty() => req.source = arg,
                _ => return Err(format!("unexpected argument {arg}\n{HELP}")),
            }
        }
        if req.source.is_empty() || logic != req.required.is_empty() {
            return Err(HELP.into());
        }
        for name in ["--target", "--out", "--yosys", "--abc"] {
            if !req.paths.contains_key(name) {
                return Err(format!("missing {name}"));
            }
        }
        for name in [
            "--vectors",
            "--iverilog",
            "--vvp",
            "--model-root",
            "--receipt",
        ] {
            let present = req.paths.contains_key(name);
            if !req.paths.contains_key("--replay") {
                if present {
                    return Err(format!("{name} requires --replay"));
                }
            } else if !present && !matches!(name, "--model-root" | "--receipt") {
                return Err(format!("--replay requires {name}"));
            }
        }
        Ok(req)
    }

    fn backend(&self) -> &'static str {
        if self.required.is_empty() {
            "gates"
        } else {
            "rtlil"
        }
    }

    fn compile(&self, work: &Path, profile: &Profile) -> Result<Compiled, String> {
        let d = &self.design;
        let files = Files {
            top: self.source.clone(),
            libs: d.libs.clone(),
            libraries: d.libraries.clone(),
            library_roots: d.library_roots.clone(),
            timing: BTreeSet::new(),
            images: d.images.clone(),
            extensions: None,
            output: Some(self.paths["--out"].to_string_lossy().into_owned()),
        };
        let (sources, selection, _) = files.load()?;
        crate::images::distinct(&files.images, sources.keys())?;
        let images = files
            .images
            .iter()
            .map(|(name, path)| Ok((name.clone(), crate::read_source(path)?)))
            .collect::<Result<BTreeMap<_, _>, String>>()?;
        let build = Project::default()
            .build_with_libraries(
                &sources,
                &files.top,
                &d.params,
                &[],
                &images,
                &selection.bindings,
            )
            .map_err(|e| files.diagnostic(e))?;
        for notice in build.notices() {
            eprintln!("{notice}");
        }
        let uses = inspect::operations(&build, profile)?;
        let backend = self.backend();
        let manifest = selection
            .inventory(&sources, "sources")
            .map_err(|e| files.diagnostic(e))?;
        let ir = Files::artifact(files.libs.is_empty(), &build, "ir", true, false)
            .map_err(|e| files.diagnostic(e))?;
        let rtl = build
            .rtl(backend, true, false)
            .map_err(|e| files.diagnostic(e))?;
        write(work, "design.il", rtl)?;
        write(work, "ir.json", format!("{ir:#}\n"))?;
        write(work, "sources.json", format!("{manifest:#}\n"))?;
        let params: BTreeMap<_, _> = d
            .params
            .iter()
            .map(|(k, v)| {
                (
                    k,
                    v.to_string()
                        .parse::<serde_json::Number>()
                        .expect("unsigned integer"),
                )
            })
            .collect();
        let request = json!({"version":1,"top":files.top,"libs":files.libs,
            "libraries":files.libraries,"library_roots":files.library_roots,
            "images":files.images,"params":params,"emit":["ir","sources",backend]});
        let image_hashes = images
            .iter()
            .map(|(k, text)| (k.clone(), digest(text)))
            .collect();
        Ok(Compiled {
            top: build.top,
            request,
            uses,
            manifest,
            image_hashes,
        })
    }

    fn build(&self, work: &Path) -> Result<Value, String> {
        let paths = &self.paths;
        let target = read(&paths["--target"])?;
        let profile = Profile::parse(&target, &self.required)?;
        let compiled = self.compile(work, &profile)?;
        let top = &compiled.top;
        let script = profile.script(top)?;
        let yosys = resolve(&paths["--yosys"])?;
        let abc = resolve(&paths["--abc"])?;
        // Built-in synthesis passes launch this exact sibling internally.
        if resolve(&yosys.with_file_name("yosys-abc"))? != abc {
            return Err("--abc must be the yosys-abc adjacent to the selected Yosys".into());
        }
        let exe = std::env::current_exe().map_err(|e| e.to_string())?;
        let tools = [("compiler", &exe), ("yosys", &yosys), ("abc", &abc)];
        let mut tool_hashes = BTreeMap::new();
        for (key, path) in tools {
            tool_hashes.insert(key, file_digest(path)?);
        }
        let versions =
            json!({"yosys":version(&yosys,&["-V"])?,"abc":version(&abc,&["-q","version"])?});
        command(work, &yosys, &["-E", "deps", "-qp", &script])?;
        let dependencies = dependencies(work)?;
        let raw = Netlist::parse(&read(&work.join("raw.json"))?)?;
        let net = Netlist::parse(&read(&work.join("mapped.json"))?)?;
        let mapped = net.module(top)?;
        let matches = inspect::inspect(raw.module(top)?, mapped, &profile, &compiled.uses)?;
        let mut counts = BTreeMap::new();
        for c in mapped.cells.values() {
            *counts.entry(&c.kind).or_insert(0usize) += 1;
        }
        let mut report = json!({
            "format":"xdl-mapping-v1", "top":top, "target":profile.target,
            "profile_sha256":digest(&target),"request":compiled.request,
            "required":self.required, "backend":self.backend(), "operations":compiled.uses,
            "matches":matches, "image_sha256":compiled.image_hashes, "tools":tool_hashes,
            "tool_versions":versions, "dependencies":dependencies,"script":script,
            "cells":counts, "status":"mapped","timing":"not_run","functional_replay":"not_run"
        });
        let mut artifacts = BTreeMap::new();
        for name in [
            "design.il",
            "ir.json",
            "sources.json",
            "raw.json",
            "mapped.json",
            "mapped.v",
        ] {
            artifacts.insert(name, file_digest(&work.join(name))?);
        }
        if let Some(contract) = paths.get("--replay") {
            let netlist = work.join("mapped.json");
            let evidence = replay(Replay {
                contract,
                netlist: &netlist,
                vectors: &paths["--vectors"],
                model_root: paths.get("--model-root").map(PathBuf::as_path),
                receipt: paths.get("--receipt").map(PathBuf::as_path),
                yosys: &yosys,
                iverilog: &paths["--iverilog"],
                vvp: &paths["--vvp"],
            })?;
            if evidence["top"] != *top {
                return Err("replay selected a different top".into());
            }
            if evidence["inputs"]["netlist"] != artifacts["mapped.json"] {
                return Err("replayed netlist changed".into());
            }
            if evidence["status"] != "passed" {
                return Err(format!(
                    "replay failed: first={}, links={}",
                    evidence["first"], evidence["pins"]["mismatches"]
                ));
            }
            report["functional_replay"] = evidence["functional_replay"].clone();
            report["replay"] = json!({"events":evidence["events"],"checked":evidence["checked"],
                "pins":evidence["pins"],"binding":evidence["binding"]});
            let replay_json = format!("{evidence:#}\n");
            artifacts.insert("replay.json", digest(&replay_json));
            write(work, "replay.json", replay_json)?;
        }
        for file in compiled.manifest["files"].as_array().unwrap() {
            let name = file["path"].as_str().unwrap();
            if file["sha256"] != file_digest(Path::new(name))? {
                return Err(format!("source changed: {name}"));
            }
        }
        for (name, path) in &self.design.images {
            if compiled.image_hashes[name] != file_digest(Path::new(path))? {
                return Err(format!("image changed: {name}"));
            }
        }
        if read(&paths["--target"])? != target {
            return Err("target changed during build".into());
        }
        for (key, path) in tools {
            if tool_hashes[key] != file_digest(path)? {
                return Err(format!("tool changed during build: {key}"));
            }
        }
        if entries(work)? != artifacts.keys().map(|&name| name.to_owned()).collect() {
            return Err("unexpected mapping artifact set".into());
        }
        report["artifacts"] = json!(artifacts);
        write(work, "report.json", format!("{report:#}\n"))?;
        Ok(report)
    }

    fn execute(&self) -> Result<Value, String> {
        let out = &self.paths["--out"];
        let tmp = std::env::temp_dir();
        let parent = if self.check {
            if !out.is_dir() || out.is_symlink() {
                return Err("expected an existing delivery directory".into());
            }
            tmp.as_path()
        } else {
            if out.exists() || out.is_symlink() {
                return Err("output already exists".into());
            }
            let parent = crate::containing_dir(out);
            fs::create_dir_all(parent).map_err(|e| format!("{}: {e}", parent.display()))?;
            parent
        };
        let scratch = Scratch::new(parent)?;
        let work = scratch.0.join("stage");
        fs::create_dir(&work).map_err(|e| e.to_string())?;
        let report = self.build(&work)?;
        if self.check {
            let expected = entries(&work)?;
            if expected != entries(out)? {
                return Err("different file set".into());
            }
            for name in expected {
                if read(&out.join(&name))? != read(&work.join(&name))? {
                    return Err(format!("different file: {name}"));
                }
            }
        } else {
            #[cfg(target_os = "linux")]
            {
                use rustix::fs::{renameat_with, RenameFlags, CWD};
                renameat_with(CWD, &work, CWD, out, RenameFlags::NOREPLACE)
                    .map_err(|e| e.to_string())?;
            }
            #[cfg(not(target_os = "linux"))]
            fs::rename(work, out).map_err(|e| e.to_string())?;
        }
        Ok(report)
    }
}

struct Compiled {
    top: String,
    request: Value,
    uses: inspect::Uses,
    manifest: Value,
    image_hashes: BTreeMap<String, String>,
}

fn resolve(path: &Path) -> Result<PathBuf, String> {
    path.canonicalize()
        .map_err(|e| format!("{}: {e}", path.display()))
}

fn entries(dir: &Path) -> Result<BTreeSet<String>, String> {
    fs::read_dir(dir)
        .map_err(|e| e.to_string())?
        .map(|entry| {
            let entry = entry.map_err(|e| e.to_string())?;
            if !entry.file_type().map_err(|e| e.to_string())?.is_file() {
                return Err(format!(
                    "expected a regular file: {}",
                    entry.path().display()
                ));
            }
            entry
                .file_name()
                .into_string()
                .map_err(|_| "invalid file name".into())
        })
        .collect()
}

fn write(work: &Path, name: &str, bytes: impl AsRef<[u8]>) -> Result<(), String> {
    fs::write(work.join(name), bytes).map_err(|e| format!("{name}: {e}"))
}

fn dependencies(work: &Path) -> Result<BTreeMap<PathBuf, String>, String> {
    let file = work.join("deps");
    let line = fs::read_to_string(&file).map_err(|e| format!("deps: {e}"))?;
    let (_, inputs) = line
        .split_once(": ")
        .ok_or("missing Yosys dependency list")?;
    let mut result = BTreeMap::new();
    for name in inputs.split_whitespace() {
        let path = Path::new(name);
        let scratch = path.ends_with("output.aig")
            && path
                .parent()
                .and_then(Path::file_name)
                .is_some_and(|p| p.to_string_lossy().starts_with("yosys-abc-"));
        if name == "design.il" || scratch {
            continue;
        }
        if !path.is_absolute() {
            return Err(format!("unsupported Yosys dependency: {name}"));
        }
        let path = resolve(path)?;
        result.insert(path.clone(), file_digest(&path)?);
    }
    fs::remove_file(&file).map_err(|e| e.to_string())?;
    Ok(result)
}

pub(crate) fn run(args: impl Iterator<Item = String>) -> Result<ExitCode, String> {
    let mut args = args.peekable();
    if args
        .peek()
        .is_some_and(|s| matches!(s.as_str(), "--help" | "-h"))
    {
        println!("{HELP}");
        return Ok(ExitCode::SUCCESS);
    }
    let report = Request::parse(args)
        .and_then(|r| r.execute())
        .map_err(|e| format!("E_MAPPING: {e}"))?;
    crate::deliver(report, None, std::iter::empty())
}
