//! Lower a checked project to the two interpreters' common graph.
//! Only the execution model expands. The project retains shared definitions.

use super::SimulationPlan;
use crate::ir::{Design, Id, Instance, Memory, Node, Op, ReadMode, Role, Signal};
use crate::project::Build;
use crate::{Error, Result};
use std::collections::{BTreeMap, BTreeSet, HashMap};

impl Build {
    /// Prepare one immutable model. Interpreter instances created from it each
    /// own a fresh register bank, even across a cache hit on the entire project.
    pub fn simulation_design(&self) -> Result<Design> {
        self.expand(&self.top, |_, _| {})
    }

    /// Reuse the root's immutable model and compiled instructions across runs.
    pub fn simulation_plan(&self) -> Result<&SimulationPlan> {
        self.specialization_plan(&self.top)
    }

    /// Run a checked specialization independently, with its own port boundary.
    /// Use Instance::definition or a key from this Build's definitions.
    pub fn specialization_plan(&self, symbol: &str) -> Result<&SimulationPlan> {
        let definition = self.definitions.get(symbol).ok_or_else(|| {
            Error::new(
                self.root().design.at,
                "E_MODULE",
                format!("unknown specialization {symbol}"),
            )
        })?;
        let cache = &definition.simulation;
        if let Some(plan) = cache.get() {
            return Ok(plan);
        }
        // Top and child exports can share a definition but have different
        // symbols in expansion diagnostics. Only cache successful expansions.
        // Only an original definition can identify the source of an inlined
        // node. Keep the first ORC limitation separate from expansion errors
        // so interpreters can still run the same model.
        #[cfg(feature = "llvm-orc")]
        let mut unsupported = None;
        #[cfg(feature = "llvm-orc")]
        let inspect = |child: &Design, path: &str| {
            if unsupported.is_none() {
                if let Err(e) = super::orc::check_width(child) {
                    let root = &definition.design.module;
                    let instance = format!("{root}.{}", path.trim_end_matches('.'));
                    unsupported = Some(e.in_instance(&instance, &child.parameters));
                }
            }
        };
        #[cfg(not(feature = "llvm-orc"))]
        let inspect = |_: &Design, _: &str| {};
        let design = self.expand(symbol, inspect)?;
        Ok(cache.get_or_init(|| {
            let plan = SimulationPlan::new(design);
            #[cfg(feature = "llvm-orc")]
            if let Some(error) = unsupported {
                plan.native.set(Err(error)).expect("new simulation plan");
            }
            Box::new(plan)
        }))
    }

    fn expand(&self, symbol: &str, mut inspect: impl FnMut(&Design, &str)) -> Result<Design> {
        let top = &self.definitions[symbol].design;
        if top.instances.is_empty() {
            return Ok(top.clone());
        }
        let forward = self.check_expansion(symbol)?;
        let mut model = Design {
            source: top.source.clone(),
            module: top.module.clone(),
            at: top.at,
            parameters: top.parameters.clone(),
            latch: None,
            domains: top.domains.clone(),
            signals: vec![],
            nodes: vec![],
            instances: vec![],
            memories: vec![],
        };
        let mut registers = vec![];
        let mut literals = BTreeMap::new();
        let root_literals = emit_literals(top, &mut model.nodes);
        let mut stack = vec![Frame::new(top, String::new(), None, root_literals)];
        while let Some(frame) = stack.last_mut() {
            if let Some(call) = frame.calls.next() {
                // The parent IDs must exist when wiring the child's inputs.
                // A forward use of an output is scheduled after all calls.
                frame.emit(&mut model.nodes, call.node_start);
                let child = &self.definitions[&call.definition].design;
                let path = format!("{}{}.", frame.prefix, call.name);
                inspect(child, &path);
                let first = *literals
                    .entry(call.definition.as_str())
                    .or_insert_with(|| emit_literals(child, &mut model.nodes));
                let next = Frame::new(child, path, Some((call, frame)), first);
                stack.push(next);
                continue;
            }
            frame.emit(&mut model.nodes, frame.design.nodes.len());
            let done = stack.pop().unwrap();
            done.connect(stack.last(), &mut model, &mut registers);
        }
        // State occupies contiguous slots. Clocks, reset polarity and trigger
        // mode have already been checked on every connection by elaboration.
        model.signals.extend(registers);
        if forward {
            schedule(&mut model)?;
        }
        Ok(model)
    }

    // The number of instances can grow exponentially even with a tiny number
    // of specializations. Estimate the whole expansion once per definition
    // before allocating the first frame, including the cost of qualified names.
    fn check_expansion(&self, symbol: &str) -> Result<bool> {
        // A standalone child must not inherit scheduling or limits from its
        // callers or siblings. The full root already covers the build order.
        let mut reachable = BTreeSet::new();
        if symbol != self.top {
            let mut pending = vec![symbol];
            while let Some(key) = pending.pop() {
                if reachable.insert(key) {
                    pending.extend(
                        self.definitions[key]
                            .design
                            .instances
                            .iter()
                            .map(|call| call.definition.as_str()),
                    );
                }
            }
        }
        let mut forward = false;
        let mut sizes = BTreeMap::<&str, (usize, usize)>::new();
        for key in &self.order {
            if !reachable.is_empty() && !reachable.contains(key.as_str()) {
                continue;
            }
            forward |= self.definitions[key].forward;
            let d = &self.definitions[key].design;
            if d.latch.is_some() {
                return Err(Error::new(
                    d.at,
                    "E_TARGET",
                    "hierarchy does not support latch definitions",
                ));
            }
            let mut records = 1usize + d.nodes.len() + d.signals.len() + d.memories.len();
            let mut names = d.signals.iter().map(|s| s.name.len()).sum::<usize>();
            for memory in &d.memories {
                names = names.saturating_add(memory.name.len() + memory.read.name.len());
            }
            for node in &d.nodes {
                // After inlining the top source path would mask the actual
                // definition of any out-of-range child operation.
                super::check_width(node).map_err(|mut e| {
                    e.source = Some(d.source.clone());
                    e.message.push_str(&format!(" in {key}"));
                    e
                })?;
                if let Op::Ref(name) = &node.op {
                    names = names.saturating_add(name.len());
                }
            }
            for call in &d.instances {
                let (count, bytes) = sizes[call.definition.as_str()];
                records = records.saturating_add(count);
                names = names
                    .saturating_add(bytes)
                    .saturating_add((call.name.len() + 1).saturating_mul(count));
            }
            if records > 1 << 20 || names > 64 << 20 {
                let mut err = Error::new(d.at, "E_TARGET", format!(
                    "{key}: simulation expansion exceeds 1048576 records or 64 MiB of name storage"));
                err.source = Some(d.source.clone());
                return Err(err);
            }
            sizes.insert(key, (records, names));
        }
        Ok(forward)
    }
}

// A literal has no incoming edges and its value, type and position are
// properties of the specialization. Keep one contiguous copy in source
// order for all instances. The guard still charges the unshared expansion.
fn emit_literals(design: &Design, nodes: &mut Vec<Node>) -> Id {
    let first = nodes.len();
    nodes.extend(
        design
            .nodes
            .iter()
            .filter(|n| matches!(n.op, Op::Const(_)))
            .cloned(),
    );
    first
}

struct Frame<'a> {
    design: &'a Design,
    prefix: String,
    caller: Option<&'a Instance>,
    // One clock history and release chain per root domain, no matter how
    // many times local names change on the way through the instance tree.
    roots: BTreeMap<&'a str, &'a str>,
    inherited: Option<&'a str>,
    calls: std::slice::Iter<'a, Instance>,
    // Local node index to absolute index in the shared execution array.
    ids: Vec<Id>,
    next_literal: Id,
}

impl<'a> Frame<'a> {
    fn new(
        design: &'a Design,
        prefix: String,
        caller: Option<(&'a Instance, &Frame<'a>)>,
        next_literal: Id,
    ) -> Self {
        let (roots, inherited) = match caller {
            None => (
                design
                    .domains
                    .keys()
                    .map(|name| (name.as_str(), name.as_str()))
                    .collect(),
                None,
            ),
            Some((call, parent)) => (
                call.domains
                    .iter()
                    .map(|(name, bound)| (name.as_str(), parent.roots[bound.as_str()]))
                    .collect(),
                call.domain
                    .as_deref()
                    .map(|name| parent.roots[name])
                    .or(parent.inherited),
            ),
        };
        Self {
            design,
            prefix,
            caller: caller.map(|(c, _)| c),
            roots,
            inherited,
            calls: design.instances.iter(),
            ids: Vec::with_capacity(design.nodes.len()),
            next_literal,
        }
    }

    fn emit(&mut self, nodes: &mut Vec<Node>, end: Id) {
        for n in &self.design.nodes[self.ids.len()..end] {
            let op = match &n.op {
                Op::Ref(name) => Op::Ref(format!("{}{name}", self.prefix)),
                Op::Const(_) => {
                    self.ids.push(self.next_literal);
                    self.next_literal += 1;
                    continue;
                }
                Op::Not(a) => Op::Not(self.ids[*a]),
                Op::Mux(c, a, b) => Op::Mux(self.ids[*c], self.ids[*a], self.ids[*b]),
                Op::Binary(op, a, b) => Op::Binary(*op, self.ids[*a], self.ids[*b]),
                Op::Slice { value, low } => Op::Slice {
                    value: self.ids[*value],
                    low: *low,
                },
            };
            self.ids.push(nodes.len());
            nodes.push(Node {
                at: n.at,
                ty: n.ty,
                op,
            });
        }
    }

    fn connect(self, parent: Option<&Frame<'_>>, model: &mut Design, registers: &mut Vec<Signal>) {
        let first = model.memories.len();
        for source in &self.design.memories {
            let mut memory = source.clone();
            memory.name.insert_str(0, &self.prefix);
            memory.read.name.insert_str(0, &self.prefix);
            memory.domain = self.roots[source.domain.as_str()].into();
            remap_ports(&mut memory, &self.ids);
            model.memories.push(memory);
        }
        for s in &self.design.signals {
            let role = match &s.role {
                // Child data ports are wires. Control bindings refer to
                // root domains and must never turn into extra vector inputs.
                Role::Input => {
                    if let Some((call, parent)) = self.caller.zip(parent) {
                        if call.controls.contains_key(&s.name) {
                            continue;
                        }
                        Role::Let {
                            bind: parent.ids[call.inputs[&s.name]],
                        }
                    } else {
                        Role::Input
                    }
                }
                Role::Output { drive } if self.caller.is_none() => Role::Output {
                    drive: self.ids[*drive],
                },
                Role::Output { drive } => Role::Let {
                    bind: self.ids[*drive],
                },
                // The child's output binding already supplies "instance.port".
                Role::InstanceOutput => continue,
                Role::Released => Role::Released,
                Role::Memory { index } => Role::Memory {
                    index: first + *index,
                },
                Role::Let { bind } => Role::Let {
                    bind: self.ids[*bind],
                },
                Role::Reg { reset, next } => Role::Reg {
                    reset: reset.map(|id| self.ids[id]),
                    next: self.ids[*next],
                },
                Role::SyncLevel { source, source_at } => Role::SyncLevel {
                    source: format!("{}{source}", self.prefix),
                    source_at: *source_at,
                },
            };
            let target = if matches!(role, Role::Reg { .. }) {
                &mut *registers
            } else {
                &mut model.signals
            };
            target.push(Signal {
                name: format!("{}{}", self.prefix, s.name),
                ty: s.ty,
                at: s.at,
                domain: if self.caller.is_none() {
                    // The top-level @async marker is not a clock domain.
                    s.domain.clone()
                } else {
                    s.domain
                        .as_deref()
                        .map(|name| self.roots[name])
                        .or(self.inherited)
                        .map(str::to_owned)
                },
                role,
            });
        }
    }
}

// Renumber every sampled operand both on inlining and after a forward
// connection changes evaluation order. Only asynchronous reads form a wire.
fn remap_ports(memory: &mut Memory, ids: &[Id]) {
    memory.read.address = ids[memory.read.address];
    memory.read.enable = memory.read.enable.map(|id| ids[id]);
    if let Some(write) = &mut memory.write {
        write.address = ids[write.address];
        write.data = ids[write.data];
        write.enable = ids[write.enable];
        write.mask = write.mask.map(|id| ids[id]);
    }
}

/// Order the flattened expressions, including aliases for child data ports.
/// The original design, instance names and per-instance register order are
/// unchanged. Both clock modes use the resulting dependency-first model.
fn schedule(model: &mut Design) -> Result<()> {
    let wires: HashMap<_, _> = model
        .signals
        .iter()
        .filter_map(|s| match s.role {
            Role::Let { bind } => Some((s.name.as_str(), bind)),
            Role::Memory { index } => {
                let read = &model.memories[index].read;
                (read.mode == ReadMode::Now).then_some((s.name.as_str(), read.address))
            }
            _ => None,
        })
        .collect();
    let order = crate::ir::dependency_order(model.nodes.len(), |id, stack| {
        let op = &model.nodes[id].op;
        if let Op::Ref(name) = op {
            stack.extend(wires.get(name.as_str()));
        }
        stack.extend(op.operands());
    })
    .map_err(|cycle| {
        Error::new(
            model.nodes[cycle[0]].at,
            "E_IR",
            "cycle in checked simulation graph",
        )
    })?;
    let mut target = vec![0; order.len()];
    for (new, old) in order.into_iter().enumerate() {
        target[old] = new;
    }
    for s in &mut model.signals {
        match &mut s.role {
            Role::Let { bind } => *bind = target[*bind],
            Role::Output { drive } => *drive = target[*drive],
            Role::Reg { reset, next } => {
                *reset = reset.map(|id| target[id]);
                *next = target[*next];
            }
            _ => (),
        }
    }
    for memory in &mut model.memories {
        remap_ports(memory, &target);
    }
    for node in &mut model.nodes {
        match &mut node.op {
            Op::Not(a) | Op::Slice { value: a, .. } => *a = target[*a],
            Op::Binary(_, a, b) => {
                *a = target[*a];
                *b = target[*b];
            }
            Op::Mux(c, a, b) => {
                *c = target[*c];
                *a = target[*a];
                *b = target[*b];
            }
            Op::Ref(_) | Op::Const(_) => (),
        }
    }
    // Apply the permutation in place, without cloning constants or path strings.
    for i in 0..target.len() {
        while target[i] != i {
            let dest = target[i];
            model.nodes.swap(i, dest);
            target.swap(i, dest);
        }
    }
    Ok(())
}
