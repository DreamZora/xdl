//! Select only after checking a contract against the elaborated candidate.
//! Workloads are observations; a low retry count is not a throughput guarantee.
use super::generate::{Plan, Policy};
use crate::extensions::{
    hash,
    output::{output_error, Staging},
};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::{collections::BTreeMap, fs, path::Path, process::ExitCode};
use xumi::ir::Role;
use xumi::sim::Values;
mod external;
mod replay;

const HELP: &str = "Usage: xumi memory select PLAN.toml --requests WRITES.jsonl
         [--select single|replicate|banked|arbitrate|parallel|macro --out DIR [--check]]
         [--macro PROFILE.toml --trust]
PLAN has the dimensions of memory generate, without policy. Optional constraints:
addresses=independent|paired, initial=unknown|prefill|zero, collision=any|reject_pair|grant_one,
throughput=any|distinct_banks|disjoint, read_mode=read_old, latency=1,
max_ram_bits, max_banks, max_register_bits, max_cycles.
Each line supplies all input pins except clk. Begin with rst=1. Unaccepted requests
retry individually in port order with reads disabled. A ranking never selects a design.
Review the profile, extension and tools before authorizing an external model.";

#[derive(Deserialize, Serialize, PartialEq, Default)]
#[serde(rename_all = "snake_case")]
enum Addresses {
    #[default]
    Independent,
    Paired,
}
#[derive(Deserialize, Serialize, PartialEq, Default)]
#[serde(rename_all = "snake_case")]
enum Initial {
    #[default]
    Unknown,
    Prefill,
    Zero,
}
#[derive(Deserialize, Serialize, PartialEq, Default)]
#[serde(rename_all = "snake_case")]
enum Collision {
    #[default]
    Any,
    RejectPair,
    GrantOne,
}
#[derive(Deserialize, Serialize, PartialEq, Default)]
#[serde(rename_all = "snake_case")]
enum Throughput {
    #[default]
    Any,
    DistinctBanks,
    Disjoint,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Intent {
    module: String,
    depth: usize,
    read_width: usize,
    write_width: usize,
    mask_grain: usize,
    readers: usize,
    writers: usize,
    #[serde(default)]
    addresses: Addresses,
    #[serde(default)]
    initial: Initial,
    #[serde(default)]
    collision: Collision,
    #[serde(default)]
    throughput: Throughput,
    read_mode: Option<String>,
    latency: Option<usize>,
    max_ram_bits: Option<usize>,
    max_cycles: Option<usize>,
    max_banks: Option<usize>,
    max_register_bits: Option<usize>,
}

impl Intent {
    fn plan(&self, policy: Policy) -> Plan {
        Plan {
            module: self.module.clone(),
            depth: self.depth,
            read_width: self.read_width,
            write_width: self.write_width,
            mask_grain: self.mask_grain,
            readers: self.readers,
            writers: self.writers,
            policy,
        }
    }

    fn parse(text: &str) -> Result<Self, String> {
        let intent: Self = toml::from_str(text).map_err(|e| e.to_string())?;
        let template = match (intent.writers, intent.readers) {
            (1, 1) => Policy::Single,
            (1, _) => Policy::Replicate,
            (2, _) => Policy::Arbitrate,
            _ => return Err("expected one or two writers".into()),
        };
        intent.plan(template).validate()?;
        if intent.addresses == Addresses::Paired
            && (intent.readers != 2
                || intent.writers != 2
                || intent.write_width != intent.read_width)
        {
            return Err("paired requires two readers, two writers and identical widths".into());
        }
        if intent.writers == 1
            && (intent.collision != Collision::Any || intent.throughput != Throughput::Any)
        {
            return Err("collision and dual-write guarantees require two writers".into());
        }
        Ok(intent)
    }

    fn require(&self, plan: &Plan, external: bool) -> Result<(), String> {
        plan.validate()?;
        if self
            .read_mode
            .as_deref()
            .is_some_and(|mode| mode != "read_old")
            || self.latency.is_some_and(|n| n != 1)
        {
            return Err("expected read_old with latency=1".into());
        }
        if self.initial == Initial::Zero {
            return Err("reset clears read results, not RAM contents".into());
        }
        if external && (self.addresses != Addresses::Paired || self.initial != Initial::Prefill) {
            return Err("macro requires addresses=paired and initial=prefill".into());
        }
        if self.collision == Collision::GrantOne && plan.policy == Policy::Parallel {
            return Err("overlap rejects both writes, expected one grant".into());
        }
        if self.collision == Collision::RejectPair && plan.policy != Policy::Parallel {
            return Err("overlap grants one write, expected rejection of both".into());
        }
        // With one grain per row, two rows in opposite banks cannot
        // conflict physically unless they conflict logically as well.
        if self.throughput == Throughput::Disjoint
            && plan.policy != Policy::Parallel
            && (plan.width() != plan.mask_grain
                || plan.depth > if plan.policy == Policy::Banked { 2 } else { 1 })
        {
            return Err("not all disjoint writes can both be granted".into());
        }
        if self.throughput == Throughput::DistinctBanks && plan.policy == Policy::Arbitrate {
            return Err("only one grant even for distinct banks".into());
        }
        Ok(())
    }
}

struct Candidate {
    cycles: usize,
    report: Value,
    files: BTreeMap<String, String>,
}

fn candidate(
    intent: &Intent,
    plan: Plan,
    rows: &[Values],
    profile: Option<&str>,
) -> Result<Candidate, String> {
    intent.require(&plan, profile.is_some())?;
    let (source, design) = plan.build(intent.addresses == Addresses::Paired)?;
    let ram: u128 = design
        .memories
        .iter()
        .map(|m| m.depth as u128 * m.width as u128)
        .sum();
    let regs: usize = design
        .signals
        .iter()
        .filter(|s| matches!(s.role, Role::Reg { .. }))
        .map(|s| s.ty.width())
        .sum();
    let reads: usize = design.memories.iter().map(|m| m.width).sum();
    if let Some(max) = intent.max_ram_bits {
        if ram > max as u128 {
            return Err(format!("logical RAM requires {ram} bits, limit {max}"));
        }
    }
    if let Some(max) = intent.max_banks {
        if design.memories.len() > max {
            return Err(format!(
                "{} logical banks, limit {max}",
                design.memories.len()
            ));
        }
    }
    if let Some(max) = intent.max_register_bits {
        if regs + reads > max {
            return Err(format!(
                "{} register bits including read ports, limit {max}",
                regs + reads
            ));
        }
    }
    let result = replay::run(intent, &plan, &design, rows, profile.is_some())?;
    if let Some(max) = intent.max_cycles {
        if result.cycles > max {
            return Err(format!(
                "workload takes {} cycles, limit {max}",
                result.cycles
            ));
        }
    }
    if let (Initial::Prefill, Some(first)) = (&intent.initial, result.unknown) {
        return Err(format!("cycle {first}: read before prefill"));
    }
    let mut report = json!({"compatible":true,"policy":plan.policy,"banks":design.memories.len(),
        "ram_bits":ram,"register_bits":regs,"read_register_bits":reads,"batches":rows.len(),
        "cycles":result.cycles,"retries":result.cycles-rows.len(),"accepted":result.accepted,
        "dual_grants":result.simultaneous,"collisions":result.collisions,"reads":result.reads,
        "first_unknown":result.unknown,"read_mode":"read_old","latency":1});
    let mut files = BTreeMap::from(plan.files(source));
    if let Some(profile) = profile {
        let (evidence, netlist) = external::qualify(profile, &plan, &result.events)?;
        report["macro"] = evidence;
        files.insert("mapped.v".into(), netlist);
    }
    Ok(Candidate {
        cycles: result.cycles,
        report,
        files,
    })
}

#[derive(Default)]
struct Options {
    plan: String,
    requests: String,
    selected: Option<String>,
    out: Option<String>,
    profile: Option<String>,
    check: bool,
    trust: bool,
}

impl Options {
    fn parse(mut args: impl Iterator<Item = String>) -> Result<Self, String> {
        let mut options = Self::default();
        while let Some(arg) = args.next() {
            let mut take = || {
                args.next()
                    .filter(|s| !s.starts_with('-') && !s.is_empty())
                    .ok_or_else(|| format!("missing argument after {arg}"))
            };
            match arg.as_str() {
                "--requests" if options.requests.is_empty() => options.requests = take()?,
                "--out" if options.out.is_none() => options.out = Some(take()?),
                "--select" if options.selected.is_none() => options.selected = Some(take()?),
                "--macro" if options.profile.is_none() => options.profile = Some(take()?),
                "--trust" if !options.trust => options.trust = true,
                "--check" if !options.check => options.check = true,
                name if !name.starts_with('-') && options.plan.is_empty() => options.plan = arg,
                _ => return Err(format!("unexpected {arg}\n{HELP}")),
            }
        }
        if options.plan.is_empty()
            || options.requests.is_empty()
            || options.selected.is_some() != options.out.is_some()
            || options.check && options.out.is_none()
        {
            return Err(HELP.into());
        }
        if options.profile.is_some() != options.trust {
            return Err(
                "E_TRUST: review --macro PROFILE before authorizing it with --trust".into(),
            );
        }
        if options.profile.is_some()
            && options
                .selected
                .as_deref()
                .is_some_and(|name| name != "macro")
        {
            return Err(
                "omit --macro and --trust when selecting a generated implementation".into(),
            );
        }
        Ok(options)
    }
}

fn check_file(out: &Path, name: &str, expected: &str) -> Result<(), String> {
    let path = out.join(name);
    if !path.symlink_metadata().is_ok_and(|meta| meta.is_file())
        || fs::read(&path).as_deref().ok() != Some(expected.as_bytes())
    {
        return Err(format!("stale {}", path.display()));
    }
    Ok(())
}

fn deliver(options: &Options, files: BTreeMap<String, String>) -> Result<(), String> {
    let out = Path::new(
        options
            .out
            .as_ref()
            .expect("selected implementation has output"),
    );
    if options.check {
        if !out.symlink_metadata().is_ok_and(|meta| meta.is_dir()) {
            return Err(format!("expected a real directory {}", out.display()));
        }
        for (name, text) in &files {
            check_file(out, name, text)?;
        }
        for item in fs::read_dir(out).map_err(output_error)? {
            let name = item.map_err(output_error)?.file_name();
            if !name.to_str().is_some_and(|id| files.contains_key(id)) {
                return Err(format!(
                    "unexpected file in selection: {}",
                    name.to_string_lossy()
                ));
            }
        }
    } else {
        let stage = Staging::new(out)?;
        for (name, content) in files {
            fs::write(stage.products.join(name), content).map_err(output_error)?;
        }
        stage.publish()?;
    }
    Ok(())
}

const STRATEGIES: [(&str, Policy); 6] = [
    ("single", Policy::Single),
    ("replicate", Policy::Replicate),
    ("arbitrate", Policy::Arbitrate),
    ("parallel", Policy::Parallel),
    ("banked", Policy::Banked),
    ("macro", Policy::Parallel),
];

fn select(options: Options) -> Result<(Value, u8), String> {
    let text = crate::read_source(&options.plan)?;
    let requests = crate::read_source(&options.requests)?;
    let intent = Intent::parse(&text).map_err(|e| format!("{}: {e}", options.plan))?;
    let rows = replay::requests(&requests).map_err(|e| format!("{}: {e}", options.requests))?;
    let pick = options.selected.as_deref();
    if let Some(name) = pick {
        if !STRATEGIES.iter().any(|(id, _)| *id == name) {
            return Err(format!("unknown strategy {name}"));
        }
    }
    let mut reports = Vec::new();
    let mut chosen = None;
    let mut fastest = Vec::new();
    let mut minimum = usize::MAX;
    for (name, policy) in STRATEGIES {
        let profile = if name == "macro" {
            let Some(path) = options.profile.as_deref() else {
                reports.push(json!({"strategy":name,"compatible":false,"reason":"requires an explicit --macro profile with executable model"}));
                continue;
            };
            Some(path)
        } else {
            None
        };
        match candidate(&intent, intent.plan(policy), &rows, profile) {
            Err(reason) => {
                reports.push(json!({"strategy":name,"compatible":false,"reason":reason}))
            }
            Ok(mut candidate) => {
                candidate.report["strategy"] = json!(name);
                let cycles = candidate.cycles;
                if cycles < minimum {
                    minimum = cycles;
                    fastest.clear();
                }
                if cycles == minimum {
                    fastest.push(name);
                }
                if pick == Some(name) {
                    let products: BTreeMap<_, _> = candidate
                        .files
                        .iter()
                        .map(|(path, data)| (path, hash(data)))
                        .collect();
                    let lock = json!({"format":"xumi-memory-selection-lock-v1",
                        "plan_sha256":hash(&text),"requests_sha256":hash(&requests),
                        "candidate":candidate.report,"products":products});
                    candidate
                        .files
                        .insert("selection.lock".into(), format!("{lock:#}\n"));
                    chosen = Some(candidate.files);
                }
                reports.push(candidate.report);
            }
        }
    }
    let (status, code) = if let Some(files) = chosen {
        deliver(&options, files)?;
        (if options.check { "checked" } else { "selected" }, 0)
    } else if pick.is_some() || fastest.is_empty() {
        ("rejected", 2)
    } else {
        ("compared", 0)
    };
    Ok((
        json!({"format":"xumi-memory-selection-v1","scope":"logical","contract":intent,
        "status":status,"selected":pick.filter(|_|code==0),"requested":pick,"fastest_on_trace":fastest,"candidates":reports}),
        code,
    ))
}

pub(super) fn run(args: impl Iterator<Item = String>) -> Result<ExitCode, String> {
    let mut args = args.peekable();
    if matches!(args.peek().map(String::as_str), Some("-h" | "--help")) {
        println!("{HELP}");
        return Ok(ExitCode::SUCCESS);
    }
    let (report, code) = Options::parse(args)
        .and_then(select)
        .map_err(|e| format!("E_MEMORY_SELECT: {e}"))?;
    crate::deliver(report, None, std::iter::empty())?;
    Ok(ExitCode::from(code))
}
