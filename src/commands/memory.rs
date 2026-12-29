//! Show expanded instance paths in the checked logical design. This report
//! deliberately counts declarations, not inferred target primitives.
use crate::{extensions, DesignArgs, Files};
use serde_json::{json, Value};
use std::collections::{BTreeMap, HashMap};
use std::process::ExitCode;
use xdl::ir::{Design, Id, Op, ReadMode, Role, Type};
use xdl::project::{Build, Project};

const HELP: &str = "Usage: xdl memory FILE [OPTIONS]
Report logical banks, clocks, read latency, masks and shared write buses as JSON.
Accepts -P NAME=VALUE, --lib FILE, --library KEY=FILE, --library-root DIR,
--image NAME=FILE, --timing FILE, --extension DIR and --extension-lock FILE.
No target mapping is implied. Compare mapped RAMs and registers separately.";

fn elaborate(top: String, mut args: DesignArgs) -> Result<Build, String> {
    let extensions = extensions::load(&args.package_dirs, &mut args.libraries)?;
    if let Some(registry) = &extensions {
        registry.check_sources(std::iter::once(&top).chain(&args.libs))?;
        if let Some(lock) = &args.lock_file {
            registry.check_lock(lock)?;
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
    Ok(build)
}

// Follow only exact aliases; two expressions computing the same bits may be
// different buses. Shared wiring does not imply equal uninitialized contents.
#[derive(Eq, PartialEq, Ord, PartialOrd)]
enum Origin<'a> {
    Signal(&'a str),
    Node(Id),
}

fn report(build: &Build, d: &Design) -> Value {
    let mut aliases = HashMap::new();
    let mut registers = 0u128;
    let mut words = BTreeMap::new();
    for s in &d.signals {
        match s.role {
            Role::Let { bind } => {
                aliases.insert(s.name.as_str(), bind);
            }
            Role::Reg { .. } => registers += s.ty.width() as u128,
            Role::Memory { index } => {
                words.insert(index, s.ty);
            }
            _ => (),
        }
    }
    let origin = |mut id: Id| {
        while let Op::Ref(name) = &d.nodes[id].op {
            let Some(&bind) = aliases.get(name.as_str()) else {
                return Origin::Signal(name.as_str());
            };
            id = bind;
        }
        Origin::Node(id)
    };
    let clock = |key: &str| {
        let domain = &d.domains[key];
        json!({"domain":key,"clock":domain.clock,"edge":format!("{:?}",domain.edge),
            "reset":domain.reset,"active_high":domain.active_high,
            "reset_mode":format!("{:?}",domain.mode)})
    };
    let mut shared = BTreeMap::<_, Vec<String>>::new();
    let mut banks = Vec::new();
    let (mut ram, mut rom, mut reads) = (0u128, 0u128, 0u128);
    for (index, bank) in d.memories.iter().enumerate() {
        let path = format!("{}.{}", build.top, bank.name);
        let bits = (bank.width * bank.depth) as u128;
        let read = &bank.read;
        let registered = read.mode != ReadMode::Now;
        if registered {
            reads += bank.width as u128;
        }
        let write = bank.write.as_ref().map(|w| {
            let pins = (
                origin(w.enable),
                origin(w.address),
                origin(w.data),
                w.mask.map(origin),
            );
            shared
                .entry((&bank.domain, bank.depth, bank.width, pins))
                .or_default()
                .push(path.clone());
            json!({"control":clock(&bank.domain),"line":w.at.line,
                "mask_bits":if w.mask.is_some() {bank.width} else {0}})
        });
        if write.is_some() {
            ram += bits;
        } else {
            rom += bits;
        }
        let mode = match read.mode {
            ReadMode::Old => "read_old",
            ReadMode::New => "read_new",
            ReadMode::Now => "read_now",
            ReadMode::Disjoint => "read_disjoint",
        };
        let kind = match words[&index] {
            Type::Bit => "bit".to_owned(),
            Type::Uint(w) => format!("uint[{w}]"),
            Type::Sint(w) => format!("sint[{w}]"),
            _ => unreachable!("checked memory word"),
        };
        let word = json!({"type":kind});
        #[cfg(feature = "named-data")]
        let word = match d.layouts.get(&read.name) {
            Some(layout) => json!({"type":layout.name,"layout":xdl::data_layout(layout)}),
            None => word,
        };
        banks.push(json!({
            "path":path,"source":bank.source.as_ref(),"line":bank.at.line,
            "width":bank.width,"depth":bank.depth,"word":word,"image":bank.image,
            "write":write, "read":{"line":read.at.line,"mode":mode,
                "latency":usize::from(registered),"control":registered.then(|| clock(&read.domain))}
        }));
    }
    let buses: Vec<_> = shared.into_values().filter(|v| v.len() > 1).collect();
    json!({"format":"xdl-memory-v1","top":build.top,"scope":"logical",
        "ram_bits":ram,"rom_bits":rom,"read_register_bits":reads,
        "register_bits":registers,"banks":banks,"shared_write_buses":buses})
}

pub(crate) fn run(mut args: impl Iterator<Item = String>) -> Result<ExitCode, String> {
    let top = args.next().ok_or(HELP)?;
    if matches!(top.as_str(), "--help" | "-h") {
        println!("{HELP}");
        return Ok(ExitCode::SUCCESS);
    }
    let mut design = DesignArgs::default();
    while let Some(arg) = args.next() {
        if !design.option(&arg, || {
            args.next()
                .ok_or_else(|| format!("missing argument after {arg}"))
        })? {
            return Err(format!("unexpected argument {arg}\n{HELP}"));
        }
    }
    let build = elaborate(top, design)?;
    let design = build
        .simulation_design()
        .map_err(|e| format!("{}: {}", e.code, e.message))?;
    for notice in build.notices() {
        eprintln!("{notice}");
    }
    crate::deliver(report(&build, &design), None, std::iter::empty())
}
