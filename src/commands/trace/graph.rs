use super::timeline::{Domain, Timeline};
use num_bigint::BigUint;
use serde::Deserialize;
use serde_json::{json, Value};
use std::collections::BTreeMap;

pub(super) fn mask(width: usize) -> BigUint {
    (BigUint::from(1u8) << width) - 1u8
}

// Every step describes just one operand of a word operation. Bit positions
// are local to that operand; in reverse we apply the inverse shift first.
#[derive(Clone, Copy)]
enum Relation {
    All,
    Condition,
    Carry,
    Shift(isize),
}

#[derive(Clone, Copy)]
struct Step {
    result: usize,
    operand: usize,
    relation: Relation,
}

impl Step {
    fn project(&self, bits: BigUint, forward: bool) -> BigUint {
        let width = if forward { self.result } else { self.operand };
        if bits.bits() == 0 {
            return bits;
        }
        match self.relation {
            Relation::All | Relation::Condition => mask(width),
            Relation::Carry if forward => {
                mask(width) ^ mask(width.min(bits.trailing_zeros().unwrap() as usize))
            }
            Relation::Carry => mask(width.min(bits.bits() as usize)),
            Relation::Shift(shift) => {
                let n = if forward { shift } else { -shift };
                let shifted = if n < 0 {
                    bits >> n.unsigned_abs()
                } else {
                    bits << n as usize
                };
                shifted & mask(width)
            }
        }
    }
}

pub(super) struct Arc {
    pub source: String,
    pub target: String,
    pub kind: &'static str,
    pub reference: Value,
    steps: Vec<Step>,
}

impl Arc {
    pub fn project(&self, bits: &BigUint, forward: bool) -> BigUint {
        let apply = |b, step: &Step| step.project(b, forward);
        if forward {
            self.steps.iter().rev().fold(bits.clone(), apply)
        } else {
            self.steps.iter().fold(bits.clone(), apply)
        }
    }
}

#[derive(Deserialize)]
struct Node {
    op: String,
    at: Value,
    width: usize,
    args: Vec<usize>,
    low: Option<usize>,
    signal: Option<String>,
    value: Option<Value>,
}

#[derive(Deserialize)]
struct Signal {
    role: String,
    at: Value,
    width: usize,
    domain: Option<String>,
    bind: Option<usize>,
    drive: Option<usize>,
    next: Option<usize>,
    reset_value: Option<usize>,
    memory: Option<String>,
}

#[derive(Deserialize)]
struct Instance {
    definition: String,
    at: Value,
    controls: BTreeMap<String, String>,
    inputs: BTreeMap<String, usize>,
}

#[derive(Default, Deserialize)]
struct ArrayViews {
    signals: BTreeMap<String, Signal>,
    nodes: Vec<Node>,
}

#[derive(Deserialize)]
struct Unit {
    #[serde(default)]
    array_views: ArrayViews,
    format: String,
    module: String,
    source: String,
    parameters: Value,
    signals: BTreeMap<String, Signal>,
    domains: BTreeMap<String, Domain>,
    nodes: Vec<Node>,
    latch: Option<Value>,
    #[serde(default)]
    instances: BTreeMap<String, Instance>,
    #[serde(default)]
    memories: BTreeMap<String, Value>,
}

impl Unit {
    fn at(&self, pos: &Value) -> Result<Value, String> {
        if ["line", "column", "end_column"]
            .iter()
            .any(|k| pos[k].as_u64().is_none())
        {
            return Err(format!("E_IR: malformed span in {}", self.source));
        }
        let mut result = pos.clone();
        result["file"] = json!(self.source);
        Ok(result)
    }

    fn validate(&self, events: bool) -> Result<(), String> {
        if !matches!(self.format.as_str(), "xumi-ir-v1" | "xumi-ir-v2") {
            return Err(format!("E_IR: unsupported IR {}", self.format));
        }
        if self.latch.is_some() || (!events && self.domains.len() > 1) {
            return Err(
                "expected combinational or single-clock synchronous IR; latches unsupported".into(),
            );
        }
        for domain in self.domains.values() {
            if !matches!(domain.edge.as_str(), "rising" | "falling" | "both") {
                return Err("E_IR: invalid clock edge".into());
            }
        }
        if self
            .nodes
            .iter()
            .any(|s| !(1..=1_048_576).contains(&s.width))
            || self
                .signals
                .values()
                .any(|s| !(1..=1_048_576).contains(&s.width))
        {
            return Err("E_IR: unsupported bit width".into());
        }
        for (i, node) in self.nodes.iter().enumerate() {
            let arity = match node.op.as_str() {
                "ref" | "const" => 0,
                "!" | "slice" | "bit_at" => 1,
                "mux" => 3,
                "+%" | "-%" | "+&" | "smul" | "umul" | "cat" | "==" | "!=" | "<" | "<=" | ">"
                | ">=" | "&" | "|" | "^" => 2,
                op => return Err(format!("E_IR: unsupported operation {op}")),
            };
            if node.args.len() != arity || node.args.iter().any(|&arg| arg >= i) {
                return Err(format!(
                    "E_IR: invalid operands at {} node {i}",
                    self.module
                ));
            }
            if matches!(node.op.as_str(), "slice" | "bit_at")
                && node.low.is_none_or(|n| {
                    n > 1_048_576 || n + node.width > self.nodes[node.args[0]].width
                })
            {
                return Err("E_IR: invalid slice bounds".into());
            }
            if node.op == "ref"
                && node
                    .signal
                    .as_ref()
                    .and_then(|n| {
                        self.signals
                            .get(n)
                            .or_else(|| self.array_views.signals.get(n))
                    })
                    .is_none_or(|s| s.width != node.width)
            {
                return Err(format!(
                    "E_IR: invalid reference in {} node {i}",
                    self.module
                ));
            }
        }
        Ok(())
    }

    fn node(&self, index: usize) -> Result<&Node, String> {
        self.nodes
            .get(index)
            .ok_or_else(|| format!("E_IR: unknown node {index} in {}", self.module))
    }

    fn projection(&self, node: &Node, i: usize) -> Step {
        let relation = match node.op.as_str() {
            "slice" | "bit_at" => Relation::Shift(-(node.low.unwrap() as isize)),
            "cat" if i == 0 => Relation::Shift(self.nodes[node.args[1]].width as isize),
            "+%" | "-%" | "+&" | "smul" | "umul" => Relation::Carry,
            "==" | "!=" | "<" | "<=" | ">" | ">=" => Relation::All,
            "mux" if i == 0 => Relation::Condition,
            _ => Relation::Shift(0),
        };
        Step {
            operand: self.nodes[node.args[i]].width,
            result: node.width,
            relation,
        }
    }
}

#[derive(Default)]
pub(crate) struct Graph {
    pub top: String,
    pub info: BTreeMap<String, Value>,
    pub(super) incoming: BTreeMap<String, Vec<usize>>,
    pub(super) outgoing: BTreeMap<String, Vec<usize>>,
    pub(super) arcs: Vec<Arc>,
    pub(super) edge: Option<String>,
    pub(super) events: Option<usize>,
    pub(super) timeline: Timeline,
}

struct Scope<'a> {
    path: &'a str,
    unit: &'a Unit,
    map: Option<&'a Value>,
}

impl Scope<'_> {
    fn driver(
        &self,
        graph: &mut Graph,
        key: &str,
        kind: &'static str,
        root: usize,
        check: Option<&Value>,
    ) -> Result<Value, String> {
        let unit = self.unit;
        let start = unit.node(root)?;
        let mut references = Vec::new();
        let mut pending = vec![(root, Vec::new())];
        let mut visits = 0;
        while let Some((id, steps)) = pending.pop() {
            visits += 1;
            if visits > 1_048_576 {
                return Err(format!("E_IR: expression too large at {key}"));
            }
            let node = &unit.nodes[id];
            if node.op == "ref" {
                let signal = node.signal.as_ref().unwrap();
                references.push(signal);
                graph.link(Arc {
                    source: format!("{}.{signal}", self.path),
                    target: key.into(),
                    kind,
                    reference: unit.at(&node.at)?,
                    steps,
                });
            } else {
                for (i, &child) in node.args.iter().enumerate().rev() {
                    let mut chain = steps.clone();
                    chain.push(unit.projection(node, i));
                    pending.push((child, chain));
                }
            }
        }
        if let Some(driver) = check {
            if driver.get("actual").unwrap_or(&driver["source"]) != &start.at
                || driver["references"] != json!(references)
            {
                return Err(format!("E_STALE_MAP: driver differs at {key}"));
            }
        }
        let mut driver = unit.at(&start.at)?;
        driver["op"] = json!(start.op);
        driver["kind"] = json!(kind);
        Ok(driver)
    }
}

impl Graph {
    fn link(&mut self, arc: Arc) {
        self.incoming
            .entry(arc.target.clone())
            .or_default()
            .push(self.arcs.len());
        self.outgoing
            .entry(arc.source.clone())
            .or_default()
            .push(self.arcs.len());
        self.arcs.push(arc);
    }

    pub(crate) fn new(
        ir: &Value,
        netmap: Option<&Value>,
        events: Option<&[Value]>,
    ) -> Result<Self, String> {
        Self::load(ir, netmap, events, false)
    }

    /// Selection needs the complete static dependency graph, not a trace
    /// clipped by time, presentation limits or the current reset state.
    pub(crate) fn dependencies(ir: &Value) -> Result<Self, String> {
        Self::load(ir, None, None, true)
    }

    pub(crate) fn neighbors(&self, path: &str, forward: bool) -> impl Iterator<Item = &str> {
        let edges = if forward {
            &self.outgoing
        } else {
            &self.incoming
        };
        edges.get(path).into_iter().flatten().map(move |&i| {
            if forward {
                self.arcs[i].target.as_str()
            } else {
                self.arcs[i].source.as_str()
            }
        })
    }

    // Keep each occurrence: one source can be both a selector and a data operand.
    pub(crate) fn sources(&self, path: &str) -> impl Iterator<Item = (&str, bool)> {
        self.incoming.get(path).into_iter().flatten().map(|&i| {
            let arc = &self.arcs[i];
            let control = matches!(arc.kind, "clock" | "reset" | "control")
                || arc
                    .steps
                    .iter()
                    .any(|step| matches!(step.relation, Relation::Condition));
            (arc.source.as_str(), control)
        })
    }

    fn load(
        ir: &Value,
        netmap: Option<&Value>,
        events: Option<&[Value]>,
        dependencies: bool,
    ) -> Result<Self, String> {
        let invalid = |e| format!("E_IR: {e}");
        let (top, mut defs): (String, BTreeMap<String, Unit>) = match ir["format"].as_str() {
            Some("xumi-ir-v1" | "xumi-ir-v2") => {
                let unit = Unit::deserialize(ir).map_err(invalid)?;
                (
                    unit.module.clone(),
                    BTreeMap::from([(unit.module.clone(), unit)]),
                )
            }
            Some("xumi-project-v1" | "xumi-project-v2") => (
                ir["top"].as_str().ok_or("E_IR: expected top")?.into(),
                BTreeMap::deserialize(&ir["definitions"]).map_err(invalid)?,
            ),
            _ => return Err("E_IR: unsupported IR format".into()),
        };
        for unit in defs.values_mut() {
            unit.validate(events.is_some() || dependencies)?;
            if !unit.array_views.signals.is_empty() {
                for (pin, s) in &unit.array_views.signals {
                    if unit.signals.contains_key(pin)
                        || s.role != "wire"
                        || !(1..=1_048_576).contains(&s.width)
                        || !s.bind.is_some_and(|id| {
                            id >= unit.nodes.len()
                                && unit
                                    .array_views
                                    .nodes
                                    .get(id - unit.nodes.len())
                                    .is_some_and(|n| n.width == s.width)
                        })
                    {
                        return Err(format!("E_IR: invalid array view {pin}"));
                    }
                }
                unit.nodes.append(&mut unit.array_views.nodes);
                unit.validate(events.is_some() || dependencies)?;
            }
        }
        if let Some(map) = netmap {
            if map["format"] != "xumi-netmap-v1"
                || map["top"] != top
                || map["definitions"]
                    .as_object()
                    .is_none_or(|m| m.len() != defs.len())
            {
                return Err("E_STALE_MAP: hierarchy differs from IR".into());
            }
        }
        let mut graph = Self {
            top: top.clone(),
            events: events.map(<[_]>::len),
            ..Default::default()
        };
        let mut pending = vec![(
            top.clone(),
            top.as_str(),
            BTreeMap::<String, String>::new(),
            Vec::new(),
        )];
        let mut paths = BTreeMap::new();
        let mut connections = BTreeMap::new();
        while let Some((path, name, bound, mut ancestors)) = pending.pop() {
            if paths.len() >= 20_000
                || ancestors.contains(&name)
                || paths.insert(path.clone(), name).is_some()
            {
                return Err("E_IR: recursive, duplicate or oversized hierarchy".into());
            }
            ancestors.push(name);
            let unit = defs
                .get(name)
                .ok_or_else(|| format!("E_IR: missing definition {name}"))?;
            let scope = Scope {
                path: &path,
                unit,
                map: netmap.map(|m| &m["definitions"][name]),
            };
            if let Some(m) = scope.map {
                if m["module"] != unit.module
                    || m["source"] != unit.source
                    || m["parameters"] != unit.parameters
                    || m["signals"]
                        .as_object()
                        .is_none_or(|s| s.len() != unit.signals.len())
                {
                    return Err(format!("E_STALE_MAP: definition differs at {path}"));
                }
            }
            for (k, domain) in &unit.domains {
                if let Some(rows) = events {
                    graph.timeline.add(
                        domain.bind(&bound),
                        (path == top).then_some(k.as_str()),
                        rows,
                    )?;
                } else if !dependencies {
                    if domain.edge == "both"
                        || graph.edge.as_ref().is_some_and(|edge| edge != &domain.edge)
                        || domain.reset.as_ref().is_some_and(|r| r.mode != "sync")
                    {
                        return Err("expected a single edge and synchronous or absent reset".into());
                    }
                    graph.edge = Some(domain.edge.clone());
                }
            }
            for (pin, s) in unit.signals.iter().chain(&unit.array_views.signals) {
                if s.role == "instance_output" {
                    continue;
                }
                let key = format!("{path}.{pin}");
                let mut info = json!({"definition":name,"role":s.role,"width":s.width,"declaration":unit.at(&s.at)?});
                let meta = if unit.array_views.signals.contains_key(pin) {
                    info["array_view"] = json!(true);
                    None
                } else {
                    scope.map.map(|m| &m["signals"][pin])
                };
                if let Some(m) = meta {
                    let role = match s.role.as_str() {
                        "register" => "reg",
                        "wire" => "let",
                        role => role,
                    };
                    if m["source"] != s.at
                        || m["role"] != role
                        || m["lsb"] != 0
                        || m["msb"] != s.width - 1
                        || !m["gates"]["name"].is_string()
                        || m["gates"]["name"] != m["rtlil"]["name"]
                        || !m["gates"]["line"].is_u64()
                    {
                        return Err(format!("E_STALE_MAP: signal differs at {key}"));
                    }
                    info["gates"] = m["gates"].clone();
                }
                let driver = match s.role.as_str() {
                    "output" => Some(("drive", s.drive)),
                    "wire" => Some(("bind", s.bind)),
                    "register" => Some(("next", s.next)),
                    "input" | "read_port" | "released" => None,
                    role => return Err(format!("E_IR: unsupported role {role}")),
                };
                if let Some((kind, index)) = driver {
                    let index = index.ok_or_else(|| format!("E_IR: no {kind} at {key}"))?;
                    info["driver"] = scope.driver(
                        &mut graph,
                        &key,
                        kind,
                        index,
                        meta.map(|m| &m["drivers"][kind]),
                    )?;
                }
                if s.role == "register" {
                    let domain = s
                        .domain
                        .as_ref()
                        .and_then(|n| unit.domains.get(n))
                        .ok_or_else(|| format!("E_IR: no domain at {key}"))?;
                    let at = unit.at(&domain.at)?;
                    if let Some(r) = &domain.reset {
                        let value = unit
                            .node(s.reset_value.ok_or("E_IR: missing reset value")?)?
                            .value
                            .as_ref()
                            .ok_or("E_IR: expected reset constant")?;
                        info["reset"] = json!({"active_high":r.active_high,"value":value});
                    }
                    if events.is_some() {
                        graph
                            .timeline
                            .registers
                            .insert(key.clone(), (domain.bind(&bound), at));
                    } else {
                        let mut control = |kind, pin: &str| {
                            graph.link(Arc {
                                source: format!("{path}.{pin}"),
                                target: key.clone(),
                                kind,
                                reference: at.clone(),
                                steps: vec![Step {
                                    result: s.width,
                                    operand: 1,
                                    relation: Relation::All,
                                }],
                            })
                        };
                        control("clock", &domain.clock);
                        if let Some(r) = &domain.reset {
                            control("reset", &r.signal);
                        }
                    }
                } else if s.role == "read_port" {
                    let memory = s.memory.as_ref().ok_or("E_IR: missing memory")?;
                    let mem = unit.memories.get(memory).ok_or("E_IR: unknown memory")?;
                    let mut boundary = json!({"memory":memory,"mode":mem["read"]["mode"].as_str().ok_or("E_IR: read mode")?,
                        "read":unit.at(&mem["read"]["at"])?,"init":mem["initial_sha256"]});
                    if !mem["image"].is_null() {
                        boundary["image"] = mem["image"].clone();
                        boundary["init_at"] = unit.at(&mem["init_at"])?;
                    }
                    if !mem["write"].is_null() {
                        boundary["write"] = unit.at(&mem["write"]["at"])?;
                        if events.is_some() {
                            let data = mem["write"]["data"]
                                .as_u64()
                                .ok_or("E_IR: memory write data")?;
                            info["driver"] = scope.driver(
                                &mut graph,
                                &key,
                                "possible_write_data",
                                data as usize,
                                None,
                            )?;
                        }
                    }
                    info["boundary"] = boundary;
                }
                graph.info.insert(key, info);
            }
            for (alias, call) in &unit.instances {
                let child = format!("{path}.{alias}");
                let instance = scope.map.map(|m| &m["instances"][alias]);
                if let Some(m) = instance {
                    if m["source"] != call.at || m["definition"] != call.definition {
                        return Err(format!("E_STALE_MAP: instance differs at {child}"));
                    }
                }
                for (pin, &index) in &call.inputs {
                    let key = format!("{child}.{pin}");
                    let driver = scope.driver(
                        &mut graph,
                        &key,
                        "connect",
                        index,
                        instance.map(|m| &m["pins"][pin]),
                    )?;
                    connections.insert(key, driver);
                }
                let mut controls = BTreeMap::new();
                for (pin, wire) in &call.controls {
                    let key = format!("{child}.{pin}");
                    controls.insert(pin.clone(), bound.get(wire).unwrap_or(wire).clone());
                    if instance.is_some_and(|m| m["pins"][pin]["references"] != json!([wire])) {
                        return Err(format!("E_STALE_MAP: control differs at {key}"));
                    }
                    let mut pos = unit.at(&call.at)?;
                    graph.link(Arc {
                        source: format!("{path}.{wire}"),
                        target: key.clone(),
                        kind: "control",
                        reference: pos.clone(),
                        steps: Vec::new(),
                    });
                    pos["kind"] = json!("control");
                    connections.insert(key, pos);
                }
                pending.push((child, call.definition.as_str(), controls, ancestors.clone()));
            }
        }
        if netmap.is_some_and(|m| m["paths"] != json!(paths)) {
            return Err("E_STALE_MAP: instance paths differ from IR".into());
        }
        for (key, driver) in connections {
            let info = graph
                .info
                .get_mut(&key)
                .filter(|s| s["role"] == "input")
                .ok_or_else(|| format!("E_IR: unresolved input {key}"))?;
            info["driver"] = driver;
        }
        for name in graph.incoming.keys().chain(graph.outgoing.keys()) {
            if !graph.info.contains_key(name) {
                return Err(format!("E_IR: unresolved connection {name}"));
            }
        }
        Ok(graph)
    }
}
