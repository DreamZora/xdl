//! Explicit formal equivalence and independent sampled scoreboards.
pub(crate) mod formal;
mod replay;
mod sat;
mod trials;

use crate::{extensions, DesignArgs, Files};
use sat::Reference;
use serde_json::{json, Value};
use std::io::{self, Write};
use std::process::ExitCode;
use std::time::Duration;
use xdl::project::{Build, Project};

const HELP: &str = "Usage: xdl verify SOURCE --spec FILE --yosys PATH [options]
       xdl verify OLD --equiv NEW --yosys PATH [options]
       xdl verify replay SOURCE --report REPORT
Use a trusted local Verilog Reference and Monitor, or compare two XDL designs.
--target sv|v|rtlil|gates (default sv), --depth N (default 8, range 2..4096),
--timeout SECONDS (default 120). Synchronous comparisons cover steps 2..N
before each rising edge, following an initial active-high synchronous reset.
All commands accept -P NAME=VALUE, --lib FILE, --library KEY=FILE and
--library-root DIR. For independent project options use xdl diff.";

#[derive(Default)]
pub(crate) struct DiffOptions {
    enabled: bool,
    yosys: Option<String>,
    target: Option<String>,
    depth: Option<usize>,
    timeout: Option<Duration>,
}

impl DiffOptions {
    pub(crate) fn option(
        &mut self,
        arg: &str,
        mut take: impl FnMut() -> Result<String, String>,
    ) -> Result<bool, String> {
        match arg {
            "--equiv" if !self.enabled => self.enabled = true,
            "--equiv-yosys" if self.yosys.is_none() => self.yosys = Some(take()?),
            "--equiv-target" if self.target.is_none() => self.target = Some(take()?),
            "--equiv-depth" if self.depth.is_none() => {
                self.depth = Some(
                    take()?
                        .parse()
                        .map_err(|_| "E_VERIFY: expected integer depth")?,
                )
            }
            "--equiv-timeout" if self.timeout.is_none() => {
                self.timeout = Some(
                    take()?
                        .parse()
                        .ok()
                        .and_then(|n| Duration::try_from_secs_f64(n).ok())
                        .filter(|t| !t.is_zero())
                        .ok_or("E_VERIFY: expected positive timeout in seconds")?,
                );
            }
            _ => return Ok(false),
        }
        Ok(true)
    }
    fn check(&self, build: &Build, reference: Reference<'_>) -> Result<Value, String> {
        let required = if self.enabled {
            "--equiv-yosys"
        } else {
            "--yosys"
        };
        let yosys = self
            .yosys
            .as_deref()
            .filter(|path| !path.is_empty())
            .ok_or_else(|| {
                format!("E_VERIFY: supply {required} PATH to select Yosys explicitly")
            })?;
        sat::check(
            build,
            reference,
            self.target.as_deref().unwrap_or("sv"),
            self.depth.unwrap_or(8),
            yosys,
            self.timeout.unwrap_or(Duration::from_secs(120)),
        )
    }

    pub(crate) fn compare(
        &self,
        old: &Build,
        new: &Build,
        report: &mut Value,
    ) -> Result<(), String> {
        if self.enabled {
            report["equivalence"] = self.check(new, Reference::Design(old))?;
        } else if self.yosys.is_some()
            || self.depth.is_some()
            || self.target.is_some()
            || self.timeout.is_some()
        {
            return Err("E_VERIFY: --equiv-* options require --equiv".into());
        }
        Ok(())
    }
}

fn elaborate(top: String, mut args: DesignArgs) -> Result<Build, String> {
    let extensions = extensions::load(&args.package_dirs, &mut args.libraries)?;
    if let Some(packages) = &extensions {
        packages.check_sources(std::iter::once(&top).chain(&args.libs))?;
        if let Some(lock) = &args.lock_file {
            packages.check_lock(lock)?;
        }
    } else if args.lock_file.is_some() {
        return Err("E_EXTENSION: expected --extension DIR".into());
    }
    args.libs.sort();
    let files = Files {
        top,
        libs: args.libs,
        libraries: args.libraries,
        library_roots: args.library_roots,
        timing: args.timing,
        images: args.images,
        extensions,
        output: None,
    };
    let (build, _) = files.build(&mut Project::default(), &args.params, std::iter::empty())?;
    for notice in build.notices() {
        eprintln!("{notice}");
    }
    Ok(build)
}

fn execute(first: String, mut args: impl Iterator<Item = String>) -> Result<Value, String> {
    let trial = matches!(first.as_str(), "score" | "stimulus");
    let replay = first == "replay";
    let top = if trial || replay {
        args.next().ok_or(HELP)?
    } else {
        first.clone()
    };
    let mut design = DesignArgs::default();
    let mut options = DiffOptions::default();
    let mut trial_args = Vec::new();
    let mut saved = None;
    let mut spec = None;
    let mut second = None;
    while let Some(arg) = args.next() {
        let mut take = || {
            args.next()
                .ok_or_else(|| format!("E_VERIFY: missing value after {arg}"))
        };
        if design.option(&arg, &mut take)? {
            continue;
        }
        match arg.as_str() {
            _ if trial => trial_args.extend([arg.clone(), take()?]),
            "--report" if replay && saved.is_none() => saved = Some(take()?),
            _ if replay => return Err("E_VERIFY: expected --report FILE".into()),
            "--spec" if spec.is_none() && second.is_none() => spec = Some(take()?),
            "--equiv" if spec.is_none() && second.is_none() => {
                second = Some(take()?);
                options.option("--equiv", &mut take)?;
            }
            "--yosys" | "--depth" | "--target" | "--timeout"
                if options.option(&format!("--equiv-{}", &arg[2..]), &mut take)? => {}
            _ => return Err(format!("E_VERIFY: duplicate or unexpected argument {arg}")),
        }
    }
    if let Some(second) = second {
        if options.yosys.is_none() {
            return Err("E_VERIFY: supply --yosys PATH to select Yosys explicitly".into());
        }
        let old = elaborate(top, design.clone())?;
        let new = elaborate(second, design)?;
        let mut report = json!({});
        options.compare(&old, &new, &mut report)?;
        Ok(report["equivalence"].take())
    } else {
        let build = elaborate(top, design)?;
        if replay {
            replay::run(&build, &saved.ok_or("E_VERIFY: expected --report FILE")?)
        } else if trial {
            trials::run(&first, &build, &formal::Interface::new(&build)?, trial_args)
        } else {
            options.check(
                &build,
                Reference::Spec(&spec.ok_or("E_VERIFY: expected --spec FILE or --equiv NEW")?),
            )
        }
    }
}

pub(crate) fn run(mut args: impl Iterator<Item = String>) -> Result<ExitCode, String> {
    let first = args.next().ok_or(HELP)?;
    if matches!(first.as_str(), "--help" | "-h") {
        println!("{HELP}\n\n{}", trials::HELP);
        return Ok(ExitCode::SUCCESS);
    }
    let result = execute(first, args).unwrap_or_else(|error| {
        let status = if error.starts_with("E_TIMEOUT:") {
            "timeout"
        } else if error.starts_with("E_UNKNOWN:") {
            "unknown"
        } else {
            "error"
        };
        json!({"status":status,"error":error})
    });
    let code = match result["status"].as_str() {
        Some("proved" | "bounded" | "sampled" | "generated") => 0,
        Some("counterexample" | "failed") => 1,
        Some("uncovered") => 3,
        Some("timeout") => 4,
        Some("unknown") => 5,
        _ => 2,
    };
    writeln!(io::stdout().lock(), "{result}").map_err(|e| format!("E_IO: {e}"))?;
    Ok(ExitCode::from(code))
}
