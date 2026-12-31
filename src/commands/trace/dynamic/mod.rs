//! Slice the actual decisions made in one replay. A static arc may depend
//! on both alternatives of a selector; only follow its sampled branch.
mod memory;
mod reference;
mod window;

use super::{graph::mask, integer, query, read_source, Graph, Options};
use num_bigint::BigUint;
use num_traits::{One, Zero};
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet, VecDeque};
use std::fmt::Write;
use window::{error, known, value, Window, Word};
use xumi::ir::{Bin, Id, Op, Role, Type};
use xumi::project::Build;
use xumi::sim::ClockAction;

pub(super) struct Stimulus {
    pub events: bool,
    pub file: String,
    pub reference: Option<String>,
    pub inputs: Option<Value>,
}

#[derive(Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
struct Instant {
    sample: usize,
    before: bool,
}

impl Instant {
    fn phase(self) -> &'static str {
        if self.before {
            "before"
        } else {
            "after"
        }
    }
    fn through(self) -> usize {
        self.sample - usize::from(self.before)
    }
}

struct Visit {
    signal: usize,
    instant: Instant,
    bits: BigUint,
    parent: Option<usize>,
    via: &'static str,
}

struct Trace<'a> {
    window: Window<'a>,
    graph: Graph,
    limit: usize,
    pending: VecDeque<Visit>,
    rows: Vec<Value>,
    stopped: BTreeSet<&'static str>,
    references: Vec<Value>,
}

impl Stimulus {
    pub fn trace(
        &self,
        build: &Build,
        path: &str,
        sample: usize,
        phase: &str,
        opts: Options<'_>,
    ) -> Result<Value, String> {
        if opts.direction != "upstream"
            || opts.edge.is_some()
            || !matches!(phase, "before" | "after")
        {
            return Err(
                "measured traces require upstream direction, design clocks and phase before|after"
                    .into(),
            );
        }
        if !(1..=4096).contains(&opts.limit)
            || opts.history > 32
            || !(1..=100_000).contains(&sample)
        {
            return Err("require limit 1..4096, history 0..32 and sample 1..100000".into());
        }
        let plan = build.simulation_plan().map_err(error)?;
        let mut trace = Trace {
            graph: Graph::dependencies(&build.dump())?,
            window: Window::replay(
                plan,
                &read_source(&self.file)?,
                self.events,
                sample,
                opts.history,
            )?,
            limit: opts.limit,
            pending: VecDeque::new(),
            rows: Vec::new(),
            stopped: BTreeSet::new(),
            references: Vec::new(),
        };
        let instant = Instant {
            sample,
            before: phase == "before",
        };
        let signal = trace.signal(path)?;
        let name = trace.path(signal);
        let def = &trace.window.design.signals[signal];
        if def.ty == Type::Clock && !self.events {
            return Err("implicit edges have no measured clock level".into());
        }
        let width = def.ty.width();
        let frame = trace.window.frame(sample);
        if instant.before && frame.before.is_none() {
            return Err("no before observation for this sample".into());
        }
        if let Some(inputs) = &self.inputs {
            let mut observed = json!({});
            for (s, v) in trace.window.design.signals.iter().zip(&frame.after.signals) {
                if matches!(s.role, Role::Input) && (self.events || s.ty != Type::Clock) {
                    observed[&s.name] = integer(&v.value);
                }
            }
            if inputs != &observed {
                return Err(format!("E_STALE: mismatch inputs differ at row {sample}"));
            }
        }
        let word = &frame.phases(instant.before).signals[signal];
        if let Some(actual) = opts.actual {
            let agrees = if actual.is_null() && self.events {
                known(word, width).is_none()
            } else {
                let (v, k) = query::decode(actual, width)?;
                v == word.value && k == word.known
            };
            if !agrees {
                return Err(format!(
                    "E_STALE: {name} at {sample} {phase} is {}, not {actual}",
                    value(word, width)
                ));
            }
        }
        let mut query =
            json!({"path":name,"sample":sample,"phase":phase,"observed":value(word,width)});
        let bits = query::selection(&mut query, width, &opts, self.events)?;
        trace.pending.push_back(Visit {
            signal,
            instant,
            bits,
            parent: None,
            via: "query",
        });
        if let Some(file) = &self.reference {
            trace.check_reference(file, instant.through())?;
        }
        trace.walk()?;
        let clocks = trace.window.clocks(sample);
        Ok(
            json!({"scope":"observed","clocks":clocks,"direction":"upstream","mode":if self.events {"events"} else {"sim"},
            "query":query,"first":trace.window.first,"rows":trace.rows,"stopped":trace.stopped,
            "reference":trace.references}),
        )
    }
}

impl Trace<'_> {
    fn local<'a>(&self, path: &'a str) -> Result<&'a str, String> {
        if path.contains('.') {
            path.strip_prefix(&self.graph.top)
                .and_then(|s| s.strip_prefix('.'))
                .ok_or_else(|| format!("expected a qualified path under {}", self.graph.top))
        } else {
            Ok(path)
        }
    }
    fn signal(&self, path: &str) -> Result<usize, String> {
        self.window
            .names
            .get(self.local(path)?)
            .copied()
            .ok_or_else(|| format!("unknown signal {path}"))
    }
    fn path(&self, signal: usize) -> String {
        format!(
            "{}.{}",
            self.graph.top, self.window.design.signals[signal].name
        )
    }

    fn ownership(&self, dest: &mut Value, path: &str, n: usize) {
        if let Some(check) = self
            .references
            .iter()
            .find(|v| v["sample"] == n && v["path"] == path)
        {
            if let Some(owner) = check.get("owner") {
                dest["owner"] = owner.clone();
            }
            if check["status"] == "matched"
                && check["action"] == "write"
                && check["transaction"].is_string()
            {
                dest["transaction"] = check["transaction"].clone();
            }
        }
    }

    fn walk(&mut self) -> Result<(), String> {
        let mut seen = BTreeMap::<_, BigUint>::new();
        while let Some(Visit {
            signal,
            instant,
            bits,
            parent,
            via,
        }) = self.pending.pop_front()
        {
            let visited = seen.entry((signal, instant)).or_default();
            let bits = &bits ^ (&bits & &*visited);
            if bits.is_zero() {
                continue;
            }
            if self.rows.len() == self.limit {
                self.stopped.insert("limit");
                break;
            }
            *visited |= &bits;
            let path = self.path(signal);
            let s = &self.window.design.signals[signal];
            let word = &self
                .window
                .frame(instant.sample)
                .phases(instant.before)
                .signals[signal];
            let mut row = self
                .graph
                .info
                .get(&path)
                .ok_or_else(|| format!("E_IR: no source for {path}"))?
                .clone();
            row["id"] = json!(self.rows.len());
            row["path"] = json!(path);
            row["bits"] = json!(format!("{bits:#x}"));
            row["sample"] = json!(instant.sample);
            row["phase"] = json!(instant.phase());
            row["parent"] = json!(parent);
            row["via"] = json!(via);
            row["value"] = value(word, s.ty.width());
            match s.role {
                Role::Input => {}
                Role::Let { bind: root } | Role::Output { drive: root } => {
                    self.expression(&mut row, instant, root, bits, "data")?
                }
                Role::Reg { next, .. } => self.register(&mut row, signal, next, instant, bits)?,
                Role::Memory { index } => self.memory(&mut row, index, instant, bits)?,
                Role::SyncLevel { ref source, .. } => {
                    let domain = s.domain.as_deref().unwrap();
                    let mut through = instant.through();
                    let mut stages = Vec::new();
                    for _ in 0..2 {
                        let Some(n) = self.window.latest(domain, through) else {
                            self.stopped.insert(self.window.boundary());
                            break;
                        };
                        stages.push(self.window.clock(domain, n));
                        if self.window.frame(n).action(domain) == ClockAction::Reset {
                            break;
                        }
                        if stages.len() == 2 {
                            self.pending.push_back(Visit {
                                signal: self.window.names[source.as_str()],
                                instant: Instant {
                                    sample: n,
                                    before: true,
                                },
                                bits,
                                parent: Some(self.rows.len()),
                                via: "synchronizer",
                            });
                            break;
                        }
                        through = n - 1;
                    }
                    row["stages"] = json!(stages);
                }
                Role::Released => {
                    self.stopped.insert("release_chain");
                }
                Role::InstanceOutput => unreachable!("flattened plan"),
            }
            self.rows.push(row);
        }
        Ok(())
    }

    // A capture of the same integer is still a write. Only a selected
    // self-reference (possibly through aliases) counts as an explicit hold.
    fn register_action(&self, signal: usize, n: usize) -> &'static str {
        let d = self.window.design;
        let s = &d.signals[signal];
        let frame = self.window.frame(n);
        match frame.action(s.domain.as_deref().unwrap()) {
            ClockAction::Hold => return "idle",
            ClockAction::Reset => return "reset",
            ClockAction::Capture => {}
        }
        let Role::Reg { mut next, .. } = s.role else {
            unreachable!()
        };
        let old = frame.before.as_ref().unwrap();
        loop {
            match &d.nodes[next].op {
                Op::Mux(c, a, b) => match known(&old.nodes[*c], 1) {
                    Some(control) => next = if control.is_one() { *a } else { *b },
                    None => return "unknown",
                },
                Op::Ref(name) if name == &s.name => return "hold",
                Op::Ref(name) => match d.signals[self.window.names[name.as_str()]].role {
                    Role::Let { bind } => next = bind,
                    _ => return "write",
                },
                _ => return "write",
            }
        }
    }

    fn register(
        &mut self,
        row: &mut Value,
        signal: usize,
        next: Id,
        instant: Instant,
        bits: BigUint,
    ) -> Result<(), String> {
        let channel = self.window.design.signals[signal]
            .domain
            .as_deref()
            .unwrap();
        let Some(n) = self.window.latest(channel, instant.through()) else {
            row["state"] = json!(self.window.boundary());
            self.stopped.insert(self.window.boundary());
            return Ok(());
        };
        let action = self.register_action(signal, n);
        row["update"] = self.window.clock(channel, n);
        row["update"]["effect"] = json!(action);
        let latest = (self.window.first..=n)
            .rev()
            .find(|&t| !matches!(self.register_action(signal, t), "idle" | "hold"));
        if let Some(t) = latest {
            let effect = self.register_action(signal, t);
            if effect != "unknown" {
                let mut update = json!({"sample":t,"effect":effect});
                self.ownership(&mut update, &self.path(signal), t);
                row["latest"] = update;
            }
        }
        if action == "reset" {
            return Ok(());
        }
        self.expression(
            row,
            Instant {
                sample: n,
                before: true,
            },
            next,
            bits,
            "next",
        )
    }

    fn expression(
        &mut self,
        row: &mut Value,
        instant: Instant,
        root: Id,
        bits: BigUint,
        role: &'static str,
    ) -> Result<(), String> {
        let d = self.window.design;
        let values = &self
            .window
            .frame(instant.sample)
            .phases(instant.before)
            .nodes;
        let width = |i: usize| d.nodes[i].ty.width();
        let mut pending = vec![(root, bits, role)];
        let mut visits = 0;
        while let Some((id, bits, via)) = pending.pop() {
            if bits.is_zero() {
                continue;
            }
            visits += 1;
            if visits > 1_048_576 {
                return Err("E_TARGET: expression trace exceeds 1048576 operands".into());
            }
            match &d.nodes[id].op {
                Op::Const(_) => {}
                Op::Ref(name) => {
                    if self.pending.len() >= 4096 {
                        self.stopped.insert("limit");
                        continue;
                    }
                    self.pending.push_back(Visit {
                        signal: self.window.names[name.as_str()],
                        instant,
                        bits,
                        parent: row["id"].as_u64().map(|id| id as usize),
                        via,
                    });
                }
                Op::Not(a) => pending.push((*a, bits, via)),
                Op::Slice { value, low } => pending.push((*value, bits << *low, via)),
                Op::Mux(c, a, b) => {
                    let control = known(&values[*c], 1);
                    let selected = match control {
                        Some(x) if x.is_one() => {
                            pending.push((*a, bits, via));
                            "then"
                        }
                        Some(_) => {
                            pending.push((*b, bits, via));
                            "else"
                        }
                        None => {
                            self.stopped.insert("unknown_control");
                            "unknown"
                        }
                    };
                    if row["choices"].is_null() {
                        row["choices"] = json!([]);
                    }
                    row["choices"].as_array_mut().unwrap().push(json!({
                        "sample":instant.sample,"phase":instant.phase(),"at":d.nodes[id].at,
                        "control":control.map(integer),"selected":selected
                    }));
                    pending.push((*c, BigUint::one(), "control"));
                }
                Op::Binary(op, a, b) => {
                    let (left, right) = match op {
                        Bin::Cat => (&bits >> width(*b), &bits & mask(width(*b))),
                        Bin::AddWrap | Bin::SubWrap | Bin::AddWide | Bin::UMul | Bin::SMul => {
                            let count = bits.bits() as usize;
                            (mask(count.min(width(*a))), mask(count.min(width(*b))))
                        }
                        Bin::And | Bin::Or | Bin::Xor => (bits.clone(), bits),
                        _ => (mask(width(*a)), mask(width(*b))),
                    };
                    pending.push((*b, right, via));
                    pending.push((*a, left, via));
                }
            }
        }
        Ok(())
    }
}

pub(super) fn render(report: &Value) -> String {
    let query = &report["query"];
    let mut text = format!(
        "observed {} {} {}: {} = {} (bits {}, history from {})\n",
        report["mode"].as_str().unwrap(),
        query["sample"],
        query["phase"].as_str().unwrap(),
        query["path"].as_str().unwrap(),
        query["observed"],
        query["bits"].as_str().unwrap(),
        report["first"]
    );
    for check in report["reference"].as_array().unwrap() {
        write!(
            &mut text,
            "reference {} {}: {}",
            check["sample"],
            check["path"].as_str().unwrap(),
            check["status"].as_str().unwrap()
        )
        .unwrap();
        for field in [
            "transaction",
            "action",
            "expected",
            "effect",
            "before",
            "after",
            "data",
            "owner",
        ] {
            if !check[field].is_null() {
                write!(&mut text, " {field}={}", check[field]).unwrap();
            }
        }
        text.push('\n');
    }
    for row in report["rows"].as_array().unwrap() {
        let src = row.get("driver").unwrap_or(&row["declaration"]);
        write!(
            &mut text,
            "#{} {} {} {} = {} ({}:{})",
            row["id"],
            row["sample"],
            row["phase"].as_str().unwrap(),
            row["path"].as_str().unwrap(),
            row["value"],
            src["file"].as_str().unwrap(),
            src["line"]
        )
        .unwrap();
        if let Some(parent) = row["parent"].as_u64() {
            write!(&mut text, " <- #{parent} {}", row["via"].as_str().unwrap()).unwrap();
        }
        if let Some(update) = row.get("update") {
            write!(
                &mut text,
                " {}@{} {}",
                update["clock"].as_str().unwrap(),
                update["sample"],
                update["effect"].as_str().unwrap()
            )
            .unwrap();
            if !row["latest"].is_null() && row["latest"]["sample"] != update["sample"] {
                write!(
                    &mut text,
                    " last {}@{}",
                    row["latest"]["effect"].as_str().unwrap(),
                    row["latest"]["sample"]
                )
                .unwrap();
            }
        }
        for choice in row["choices"].as_array().into_iter().flatten() {
            write!(
                &mut text,
                " if {} -> {}",
                choice["control"],
                choice["selected"].as_str().unwrap()
            )
            .unwrap();
        }
        if let Some(read) = row.get("read") {
            write!(
                &mut text,
                " read@{} address={}",
                read["sample"], read["address"]
            )
            .unwrap();
        }
        for write in row["writes"].as_array().into_iter().flatten() {
            write!(
                &mut text,
                " {} <- write@{} data={} mask={}",
                write["bits"].as_str().unwrap(),
                write["sample"],
                write["data"],
                write["mask"]
            )
            .unwrap();
            if let Some(owner) = write.get("owner") {
                write!(&mut text, " owner={}", owner["actual"]).unwrap();
            }
        }
        if let Some(stages) = row.get("stages") {
            write!(&mut text, " stages={stages}").unwrap();
        }
        text.push('\n');
    }
    if report["stopped"] != json!([]) {
        writeln!(&mut text, "stopped at {}", report["stopped"]).unwrap();
    }
    text
}
