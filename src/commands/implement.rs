//! Native physical delivery: no subprocess, script, or external intermediate.
mod checkpoint;
use super::{device, digest, project};
use crate::extensions::output::{output_error, Staging};
use crate::{DesignArgs, Files};
use checkpoint::State;
use serde::Deserialize;
use serde_json::{json, Value};
use std::borrow::Cow;
use std::cell::OnceCell;
use std::collections::BTreeMap;
use std::fs;
use std::io::{self, BufRead, Write};
use std::path::{Path, PathBuf};
use std::process::ExitCode;
use xumi::fabric::{
    description::Description,
    interface,
    pir::{incremental::Proposal, Algorithm, Delivery, Fabric, Synthesis},
    profile::Profile,
    timing::ClockPlan,
    PinMap,
};
use xumi::project::{Build, Project};

const HELP: &str =
    "Usage: xumi implement TOP.xum [design options] | MANIFEST.toml [--config NAME] [--locked]
       --device-data DIR --pins PINS.json [--seed N] [--opt PROFILE] --out NEW_DIR
       [--solver negotiated | --solver branch [--threads N]] [--checkpoint] [--resume FILE]
       xumi implement --session --device-data DIR
Session: one JSON array of arguments per line, omitting implement and --device-data.
The checked device stays fixed until EOF. Only a published result replaces the last
candidate. Save checkpoint.json alongside the image with --checkpoint.
Profiles: area-1..3, balanced-1..3, timing-1..3. Explicit optimization requires
complete models for applicable paths. Check device data with xumi device check DIR.
Read named, compiled or legacy device data. The pin file names the part, package
and every port bit's pad. For named data, disabled_switches lists switches that
must be off in the final image. No external tool or package command is executed.
Writes image.bit, circuit.json, layout.json and report.json together.
A generated image is not timing sign-off, independent readback or board validation.";

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Constraints {
    part: String,
    package: String,
    #[serde(deserialize_with = "xumi::fabric::unique_pins")]
    pins: PinMap,
    clock_plan: Option<ClockPlan>,
    interfaces: Option<interface::Bindings>,
    #[serde(default, deserialize_with = "device::disabled_switches")]
    disabled_switches: Vec<String>,
}

// Keep the device and its cached identity immutable across session requests.
struct Board<'a> {
    pins: PinMap,
    bindings: Cow<'a, Value>,
    disabled_switches: Option<Vec<String>>,
    fabric: Fabric<'a>,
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
    opt: Option<Profile>,
    solver: Option<Algorithm>,
    checkpoint: bool,
    resume: Option<PathBuf>,
}

impl Request {
    fn parse(
        mut args: impl Iterator<Item = String>,
        pinned: Option<&Path>,
    ) -> Result<Self, String> {
        let mut design = DesignArgs::default();
        let (mut top, mut config, mut data, mut pins, mut out, mut seed) =
            (None, None, pinned.map(Path::to_owned), None, None, None);
        let mut locked = false;
        let mut opt = None;
        let (mut solver, mut threads, mut resume) = (None, None, None);
        let mut checkpoint = false;
        while let Some(arg) = args.next() {
            let mut take = || {
                args.next()
                    .ok_or_else(|| format!("E_IMPLEMENT: missing value after {arg}"))
            };
            match arg.as_str() {
                "--config" if config.is_none() => config = Some(take()?),
                "--locked" if !locked => locked = true,
                "--opt" if opt.is_none() => {
                    opt = Some(
                        take()?
                            .parse()
                            .map_err(|e: String| format!("E_IMPLEMENT: {e}"))?,
                    );
                }
                "--checkpoint" if !checkpoint => checkpoint = true,
                "--resume" if resume.is_none() => resume = Some(PathBuf::from(take()?)),
                "--solver" if solver.is_none() => solver = Some(take()?),
                "--threads" if threads.is_none() => {
                    threads = Some(
                        take()?
                            .parse::<usize>()
                            .ok()
                            .filter(|&n| n > 0)
                            .ok_or("E_IMPLEMENT: --threads requires a positive count")?,
                    );
                }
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
        let solver = match solver.as_deref() {
            Some("branch") => Some(Algorithm::Branch {
                threads: threads.unwrap_or(1),
            }),
            _ if threads.is_some() => {
                return Err("E_IMPLEMENT: --threads requires --solver branch".into())
            }
            Some("negotiated") => Some(Algorithm::Negotiated),
            None => None,
            _ => return Err("E_IMPLEMENT: expected --solver negotiated or branch".into()),
        };
        Ok(Self {
            solver,
            resume,
            checkpoint,
            top,
            design,
            config,
            locked,
            data,
            pins,
            out,
            seed: seed.unwrap_or(1),
            opt,
        })
    }

    fn snapshot(&self, cache: &mut Project) -> Result<(Files, Build, Value), String> {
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
                    .snapshot_in(self.top.clone(), Some(dest), None, cache)?;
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
        let (files, build, plan) = project::snapshot_in(
            Path::new(&self.top),
            self.config.as_deref(),
            &dirs,
            self.locked,
            None,
            cache,
        )?;
        project::protect_output(&plan, dest).map_err(|e| format!("E_OUTPUT: {e}"))?;
        Ok((files, build, plan))
    }

    fn profile<'a>(&self, plan: &'a Value) -> Result<Option<(Profile, &'a str)>, String> {
        let selected = &plan["implementation"];
        let declared = selected["opt"].as_str().map(str::parse).transpose()?;
        if let Some(profile) = self.opt {
            if self.locked && declared != Some(profile) {
                return Err(format!(
                    "E_LOCK: --opt {profile} differs from the locked implementation"
                ));
            }
            return Ok(Some((profile, "cli")));
        }
        Ok(declared.map(|p| {
            (
                p,
                selected["source"]
                    .as_str()
                    .expect("selected implementation origin"),
            )
        }))
    }

    fn bind<'a>(&self, plan: &Value, target: &Target<'a>) -> Result<Board<'a>, String> {
        let bytes = fs::read(&self.pins).map_err(|e| format!("{}: {e}", self.pins.display()))?;
        let constraints: Constraints =
            serde_json::from_slice(&bytes).map_err(|e| format!("{}: {e}", self.pins.display()))?;
        let device = target.fabric.device;
        let mut bindings = Cow::Borrowed(target.bindings);
        if constraints.part != device.part || constraints.package != device.package {
            return Err(format!(
                "target part/package mismatch: pins require {}-{}, data describes {}-{}",
                constraints.part, constraints.package, device.part, device.package
            ));
        }
        if let Some(clock_plan) = constraints.clock_plan {
            if bindings.is_null() {
                return Err("clock_plan requires named device data with timing scenarios".into());
            }
            bindings.to_mut()["clock_plan"] = json!(clock_plan);
        }
        if let Some(requests) = constraints.interfaces {
            interface::bind(bindings.to_mut(), &constraints.pins, requests)?;
        }
        let lock = &plan["lock"]["target"];
        if let Some(name) = lock["selected"]["device"].as_str() {
            let config = &lock["packages"][name]["config"];
            for (key, actual) in [
                ("part", &device.part),
                ("package", &device.package),
                ("fabric_sha256", target.metadata_id),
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
        let names = constraints.disabled_switches;
        Ok(Board {
            pins: constraints.pins,
            bindings,
            fabric: target.fabric.with_disabled_switches(&names)?,
            disabled_switches: (!names.is_empty()).then_some(names),
        })
    }
}

struct Target<'a> {
    fabric: Fabric<'a>,
    bindings: &'a Value,
    identity: &'a Value,
    metadata_id: &'a String,
    physical_id: OnceCell<String>,
}

impl<'a> Target<'a> {
    fn new((desc, identity, metadata_id): &'a (Description, Value, String)) -> Self {
        Self {
            fabric: Fabric::from_description(desc),
            bindings: &desc.bindings,
            identity,
            metadata_id,
            physical_id: OnceCell::new(),
        }
    }
}

struct Attempt<'a> {
    req: &'a Request,
    view: Synthesis<'a>,
    target: &'a Target<'a>,
    board: &'a Board<'a>,
    profile: Option<Profile>,
    controls: Value,
    design: Value,
}

impl Attempt<'_> {
    fn choose(&self, prior: Option<&State>) -> Result<(Delivery, Value), String> {
        let req = self.req;
        let Board {
            fabric,
            bindings,
            pins,
            ..
        } = self.board;
        let rebuilt = |reason: Value| {
            json!({"action":"rebuild","invalidated":reason,
                "timing":{"action":"recompute", "reason":"rebuild", "reused_paths":0, "reused_corners":[]},
                "reused_edges":0,"reused_sites":0})
        };
        let rebuild = |reason: Value| {
            let delivery = self.view.run_indexed(
                fabric,
                bindings,
                pins,
                req.seed,
                self.profile,
                req.solver,
            )?;
            Ok((delivery, rebuilt(reason)))
        };
        let saved;
        let prior = if let Some(path) = &req.resume {
            let (state, matches) = self.target.resume(path)?;
            if !matches {
                return rebuild(json!(["device"]));
            }
            saved = state;
            &saved
        } else if let Some(prior) = prior {
            prior
        } else {
            return rebuild(json!(["initial"]));
        };
        let changed = self
            .controls
            .as_object()
            .expect("physical controls")
            .keys()
            .filter(|key| self.controls[*key] != prior.controls[*key])
            .collect::<Vec<_>>();
        if !changed.is_empty() {
            return rebuild(json!(changed));
        }
        // A saved winner cannot stand in for a comparison against all current
        // covers. Do not import scores or stale timing coverage from disk.
        if let Some(profile) = self.profile {
            let Some(ranking) = prior.ranking.as_ref().filter(|_| {
                self.design["parameters"] == prior.design["parameters"]
                    && self.design["images"] == prior.design["images"]
            }) else {
                return rebuild(json!(["ranking"]));
            };
            let (mut delivery, reuse) = prior
                .proposal
                .rerank(
                    &self.view,
                    fabric,
                    bindings,
                    pins,
                    profile,
                    (req.seed, req.solver),
                )
                .map_err(|e| format!("E_IMPLEMENT: {e}"))?;
            if let Some(work) = reuse {
                delivery.optimization = ranking.clone();
                return Ok((delivery, work));
            }
            return Ok((delivery, rebuilt(json!(["ranking"]))));
        }
        let repair = req
            .solver
            .filter(|_| req.resume.is_none())
            .map(|s| (s, req.seed));
        let strict = req.resume.is_some() && prior.design == self.design;
        let result = if req.resume.is_some()
            && prior.design["sources"] == self.design["sources"]
            && prior.design["images"] == self.design["images"]
            && prior.design["parameters"] != self.design["parameters"]
        {
            prior
                .proposal
                .resume_parameters(&self.view, fabric, bindings, pins)
        } else {
            prior
                .proposal
                .reconsider(&self.view, fabric, bindings, pins, repair)
        };
        match result {
            Ok(Some(result)) => Ok(result),
            Ok(None) if strict => Err("E_CHECKPOINT: stale mapping or endpoints".into()),
            Err(e) if strict => Err(format!("E_CHECKPOINT: {e}")),
            Ok(None) => rebuild(json!(["topology"])),
            Err(e) => rebuild(json!(["proposal", e])),
        }
    }
}

#[derive(Default)]
struct Session {
    project: Project,
    previous: Option<State>,
}

impl Session {
    fn deliver(&mut self, req: Request, pinned: Option<&Target<'_>>) -> Result<String, String> {
        let mut draft = self.project.clone();
        let (files, build, project) = req.snapshot(&mut draft)?;
        for notice in build.notices() {
            eprintln!("{notice}");
        }
        let design = build.simulation_design().map_err(|e| files.diagnostic(e))?;
        let profile = req.profile(&project)?;
        let data_error = |e| format!("E_DEVICE_DATA: {e}");
        let loaded;
        let local;
        let target = if let Some(target) = pinned {
            target
        } else {
            loaded = device::load(&req.data).map_err(data_error)?;
            local = Target::new(&loaded);
            &local
        };
        let board = req.bind(&project, target).map_err(data_error)?;
        let constraints = build.timing_json();
        let sources = build
            .source_files()
            .map(|(p, s)| (p, digest(s)))
            .collect::<BTreeMap<_, _>>();
        let images = build
            .images()
            .iter()
            .map(|(p, s)| (p, digest(s)))
            .collect::<BTreeMap<_, _>>();
        let opt = profile.map(|p| p.0);
        let incremental = pinned.is_some() || req.checkpoint || req.resume.is_some();
        let attempt = Attempt {
            req: &req,
            view: Synthesis {
                design: &design,
                timing: &build.timing,
            },
            target,
            board: &board,
            profile: opt,
            controls: if incremental {
                json!({
                    "top":build.top, "pins":board.pins, "clock_plan":board.bindings["clock_plan"],
                    "disabled_switches":board.disabled_switches, "interfaces":board.bindings["interface_bindings"],
                    "timing":checkpoint::timing_key(&constraints),
                    "seed":req.seed, "solver":req.solver, "opt":opt
                })
            } else {
                Value::Null
            },
            design: if incremental {
                json!({"sources":sources.values().collect::<Vec<_>>(), "images":images,
                    "parameters":constraints["parameters"]})
            } else {
                Value::Null
            },
        };
        let (mut delivery, mut reuse) = attempt.choose(self.previous.as_ref())?;
        let next = if pinned.is_some() || req.checkpoint {
            Some(State {
                controls: attempt.controls,
                design: attempt.design,
                ranking: opt
                    .filter(|_| pinned.is_some())
                    .map(|_| delivery.optimization.clone()),
                proposal: Proposal::capture(&board.fabric, &mut delivery)
                    .map_err(|e| format!("E_CHECKPOINT: {e}"))?,
            })
        } else {
            None
        };
        let Delivery {
            circuit,
            layout,
            analysis,
            image,
            mapping,
            optimization,
            router,
            transfer,
            ..
        } = delivery;
        let device = board.fabric.device;
        let graph = board.fabric.graph;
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
            "data_sha256":target.identity,"seed":req.seed,"pins":board.pins,"resources":resources,
            "project":project["identity"],"config":req.config,"constraints":constraints,
            "sources":sources,"images":images,
            "timing_files":build.timing_files().iter().map(|(p,s)|(p,digest(s))).collect::<BTreeMap<_,_>>(),
            "switches":switches,"unknown_switch_delays":unknown,
            "image_bytes":image.len(),"image_sha256":digest(&image),
            "circuit_sha256":digest(&circuit_bytes),"layout_sha256":digest(&layout_bytes),
            "timing":"not_verified","board":"not_run","independent_readback":"not_run"
        });
        report["timing_analysis"] = analysis;
        if let Some(names) = board.disabled_switches {
            report["disabled_switches"] = names.into();
        }
        if let Some(router) = router {
            report["router"] = router;
        }
        if let Some(solver) = req.solver {
            report["solver"] = json!(solver);
        }
        if device.schema != 1 {
            report["mapping"] = mapping.into();
            if !board.bindings.is_null() {
                report["device_bindings"] = board.bindings.into_owned();
            }
        }
        if let Some((opt, source)) = profile {
            report["optimization"] = optimization;
            report["optimization"]["opt"] = json!(opt);
            report["optimization"]["source"] = source.into();
        }
        if incremental {
            if pinned.is_some() {
                reuse["transfer"] = transfer;
            }
            reuse["from"] = json!(if req.resume.is_some() {
                "checkpoint"
            } else if self.previous.is_some() {
                "session"
            } else {
                "none"
            });
            reuse["device_index_reused"] = json!(self.previous.is_some());
            reuse["definitions_reused"] = json!(build.reused);
            reuse["definitions_rebuilt"] = json!(build.rebuilt);
            reuse["checkpoint_written"] = json!(req.checkpoint);
            report["incremental"] = reuse;
        }
        let receipt = serde_json::to_string(&report).map_err(json_error)?;
        let stage = Staging::new(&req.out)?;
        if req.checkpoint {
            let bytes = target.checkpoint(next.as_ref().expect("checkpoint requested"))?;
            fs::write(stage.products.join("checkpoint.json"), bytes).map_err(output_error)?;
        }
        for (name, bytes) in [
            ("image.bit", image.as_slice()),
            ("layout.json", &layout_bytes),
            ("circuit.json", &circuit_bytes),
            ("report.json", receipt.as_bytes()),
        ] {
            fs::write(stage.products.join(name), bytes).map_err(output_error)?;
        }
        stage.publish()?;
        self.project = draft;
        self.previous = next;
        Ok(receipt)
    }
}

fn session(data: &Path) -> Result<ExitCode, String> {
    let loaded = device::load(data).map_err(|e| format!("E_DEVICE_DATA: {e}"))?;
    let mut target = Target::new(&loaded);
    target.fabric = target.fabric.for_session();
    let mut session = Session::default();
    let mut output = io::stdout().lock();
    let io_error = |e| format!("E_IO: {e}");
    for line in io::stdin().lock().split(b'\n') {
        let bytes = line.map_err(io_error)?;
        let reply = serde_json::from_slice::<Vec<String>>(&bytes)
            .map_err(|e| format!("E_REQUEST: {e}"))
            .and_then(|args| Request::parse(args.into_iter(), Some(data)))
            .and_then(|req| session.deliver(req, Some(&target)))
            .unwrap_or_else(|e| json!({"status":"failed","error":e}).to_string());
        writeln!(output, "{reply}")
            .and_then(|()| output.flush())
            .map_err(io_error)?;
    }
    Ok(ExitCode::SUCCESS)
}

pub(super) fn run(args: impl Iterator<Item = String>) -> Result<ExitCode, String> {
    let mut args = args.peekable();
    if matches!(args.peek().map(String::as_str), Some("--help" | "-h")) {
        println!("{HELP}");
        return Ok(ExitCode::SUCCESS);
    }
    if args.peek().is_some_and(|arg| arg == "--session") {
        args.next();
        if let (Some(flag), Some(dir), None) = (args.next(), args.next(), args.next()) {
            if flag == "--device-data" {
                return session(Path::new(&dir));
            }
        }
        return Err(format!(
            "E_IMPLEMENT: expected --session --device-data DIR\n{HELP}"
        ));
    }
    let req = Request::parse(args, None)?;
    let receipt = Session::default().deliver(req, None)?;
    println!("{receipt}");
    Ok(ExitCode::SUCCESS)
}
