//! Lower a checked project to the two interpreters' common graph.
//! Only the execution model expands. The project retains shared definitions.

use super::plan::{Instruction, Program};
use super::SimulationPlan;
use crate::ir::{Design, Id, Instance, Node, Op, ReadMode, Role, Signal};
use crate::project::Build;
use crate::{Error, Result};
use std::borrow::Cow;
use std::collections::{BTreeMap, BTreeSet, HashMap};

/// One entry per used specialization, regardless of instance multiplicity.
/// A whole-plan hit reuses all its definitions without touching the linker.
#[derive(Debug, Default, serde::Serialize)]
pub struct FragmentStats {
    pub compiled: Vec<String>,
    pub reused: Vec<String>,
    pub instances: BTreeMap<String, usize>,
    pub linked: bool,
}

#[derive(Debug)]
pub(crate) struct Fragment {
    reads: Vec<Id>,
    literals: Vec<Id>,
    operations: Box<[(Id, Instruction)]>,
    instance_nodes: usize,
    instance_signals: usize,
    registers: usize,
    child_controls: usize,
}

impl Fragment {
    fn compile(design: &Design) -> Self {
        let mut literals = Vec::new();
        let reads = read_aliases(design, |id| literals.push(id));
        let mut operations = Vec::new();
        let mut instance_nodes = 0;
        for (id, node) in design.nodes.iter().enumerate() {
            if reads[id] == id && !matches!(node.op, Op::Const(_)) {
                instance_nodes += 1;
                if !matches!(node.op, Op::Ref(_)) {
                    operations.push((id, Instruction::lower(design, id, |a| a)));
                }
            }
        }
        let mut instance_signals = 0;
        let mut registers = 0;
        for signal in &design.signals {
            if !matches!(signal.role, Role::InstanceOutput) {
                instance_signals += 1;
            }
            registers += usize::from(matches!(signal.role, Role::Reg { .. }));
        }
        let child_controls = design
            .instances
            .iter()
            .map(|call| call.controls.len())
            .sum();
        Self {
            reads,
            literals,
            operations: operations.into_boxed_slice(),
            instance_nodes,
            instance_signals,
            registers,
            child_controls,
        }
    }
}

#[derive(Default)]
struct Linker {
    stats: FragmentStats,
    operations: Vec<(Id, Instruction)>,
}

impl Linker {
    fn fragment<'a>(&mut self, build: &'a Build, key: &str) -> &'a Fragment {
        let definition = &build.definitions[key];
        let mut compiled = false;
        let fragment = definition.fragment.get_or_init(|| {
            compiled = true;
            Box::new(Fragment::compile(&definition.design))
        });
        if compiled {
            self.stats.compiled.push(key.to_owned());
        } else {
            self.stats.reused.push(key.to_owned());
        }
        fragment
    }
}

impl Build {
    /// Prepare one immutable model. Interpreter instances created from it each
    /// own a fresh register bank, even across a cache hit on the entire project.
    pub fn simulation_design(&self) -> Result<Design> {
        self.expand(&self.top, None)
    }

    /// Reuse the root's immutable model and compiled instructions across runs.
    pub fn simulation_plan(&self) -> Result<&SimulationPlan> {
        self.specialization_plan(&self.top)
    }

    /// Reuse relocatable instructions across edits. Keep separate final slot
    /// layouts for explicit events and implicit steps, as for simulation_plan.
    pub fn incremental_simulation_plan(
        &self,
        explicit: bool,
    ) -> Result<(&SimulationPlan, FragmentStats)> {
        let definition = self.root();
        let cache = &definition.simulation;
        let mut linker = Linker::default();
        let plan = if let Some(plan) = cache.get().filter(|p| p.has_program(explicit)) {
            linker.stats.reused.clone_from(&self.order);
            plan.as_ref()
        } else {
            let plan = if definition.design.instances.is_empty() {
                let fragment = linker.fragment(self, &self.top);
                linker.operations.extend_from_slice(&fragment.operations);
                self.simulation_plan()?
            } else {
                let model = self.expand(&self.top, Some(&mut linker))?;
                cache
                    .get_or_init(|| Box::new(SimulationPlan::new(model)))
                    .as_ref()
            };
            // Store any error as for the ordinary lazy compiler. The engine
            // still validates eligibility before observing the program.
            let program = if explicit { &plan.events } else { &plan.steps };
            let _ = program.get_or_init(|| {
                linker.stats.linked = true;
                Program::assemble(plan.design(), explicit, Some(linker.operations))
            });
            plan
        };
        // The immutable root owns a fixed transitive hierarchy. Do not walk
        // every instance on a hit merely to describe this identical plan.
        if linker.stats.instances.is_empty() {
            linker.stats.instances = plan
                .instances
                .get_or_init(|| self.instance_counts())
                .clone();
        } else {
            plan.instances
                .get_or_init(|| linker.stats.instances.clone());
        }
        Ok((plan, linker.stats))
    }

    fn instance_counts(&self) -> BTreeMap<String, usize> {
        // Charge each call site by its caller's actual multiplicity. Traverse
        // definitions only after the expansion budget has been checked.
        let mut counts = BTreeMap::from([(self.top.as_str(), 1)]);
        for key in self.order.iter().rev() {
            let count = counts[key.as_str()];
            for call in &self.definitions[key].design.instances {
                *counts.entry(call.definition.as_str()).or_default() += count;
            }
        }
        counts.into_iter().map(|(k, n)| (k.to_owned(), n)).collect()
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
        // No flattening is needed for an instance-free graph. Keep only its
        // immutable IR alive in the plan, avoiding a definition/cache cycle.
        if definition.design.instances.is_empty() {
            return Ok(
                cache.get_or_init(|| Box::new(SimulationPlan::shared(definition.graph.clone())))
            );
        }
        let plan = self.expanded_plan(symbol, &[])?;
        Ok(cache.get_or_init(|| Box::new(plan)))
    }

    /// Create a separate plan with the requested signals as extra observations.
    /// Paths include the top module and name flattened signals, e.g. Top.u.count.
    /// Never changes the shared hardware definitions or the cached normal plan.
    pub fn probed_simulation_plan(&self, paths: &[String]) -> Result<SimulationPlan> {
        #[cfg(all(feature = "named-data", feature = "static-generate"))]
        if !paths.is_empty() {
            let names: BTreeSet<_> = paths.iter().filter_map(|p| p.rsplit('.').next()).collect();
            if self
                .definitions
                .values()
                .filter_map(|d| d.views.as_ref())
                .any(|v| v.signals.iter().any(|s| names.contains(s.name.as_str())))
            {
                return self.with_array_views().expanded_plan(&self.top, paths);
            }
        }
        self.expanded_plan(&self.top, paths)
    }

    fn expanded_plan(&self, symbol: &str, paths: &[String]) -> Result<SimulationPlan> {
        // Top and child exports can share a definition but have different
        // symbols in expansion diagnostics. Only cache successful expansions.
        let mut design = self.expand(symbol, None)?;
        if !paths.is_empty() {
            add_probes(&mut design, paths)?;
        }
        Ok(SimulationPlan::new(design))
    }

    fn expand(&self, symbol: &str, mut linker: Option<&mut Linker>) -> Result<Design> {
        let top = &self.definitions[symbol].design;
        if top.instances.is_empty() {
            return Ok(top.clone());
        }
        let (forward, keys) = self.check_expansion(symbol)?;
        let mut model = Design {
            #[cfg(feature = "interfaces")]
            interface_pins: top.interface_pins.clone(),
            source: top.source.clone(),
            module: top.module.clone(),
            at: top.at,
            parameters: top.parameters.clone(),
            bool_parameters: top.bool_parameters.clone(),
            latch: None,
            domains: top.domains.clone(),
            signals: vec![],
            nodes: vec![],
            instances: vec![],
            #[cfg(feature = "named-data")]
            layouts: Default::default(),
            memories: vec![],
        };
        let mut registers = vec![];
        // Expansion has passed the resource limits. Count the slots actually
        // emitted, not the conservative budget which also charges aliases.
        let (mut nodes, mut signals, mut state, mut controls, mut ops) = (0, 0usize, 0, 0, 0);
        if let Some(link) = linker.as_deref_mut() {
            link.stats.instances = self.instance_counts();
        }
        let layouts: BTreeMap<_, _> = keys
            .into_iter()
            .map(|key| {
                let design = &self.definitions[key].design;
                let fragment = linker.as_deref_mut().map(|link| {
                    let f = link.fragment(self, key);
                    let count = link.stats.instances[key];
                    nodes += count * f.instance_nodes;
                    signals += count * f.instance_signals;
                    state += count * f.registers;
                    controls += count * f.child_controls;
                    ops += count * f.operations.len();
                    f
                });
                (key, Layout::new(design, &mut model.nodes, fragment))
            })
            .collect();
        let mut empty = Vec::new();
        let operations = if let Some(link) = linker {
            // Layout has already emitted the shared literals. Child clocks
            // and resets bind to their parent rather than allocating pins.
            model.nodes.reserve_exact(nodes);
            model
                .signals
                .reserve_exact(signals.saturating_sub(controls));
            registers.reserve_exact(state);
            link.operations.reserve_exact(ops);
            &mut link.operations
        } else {
            &mut empty
        };
        let mut stack = vec![Frame::new(top, String::new(), None, &layouts[symbol])];
        while let Some(frame) = stack.last_mut() {
            if let Some(call) = frame.calls.next() {
                // The parent IDs must exist when wiring the child's inputs.
                // A forward use of an output is scheduled after all calls.
                frame.emit(&mut model.nodes, operations, call.node_start);
                let child = &self.definitions[&call.definition].design;
                let path = [frame.prefix.as_str(), call.name.as_str(), "."].concat();
                let layout = &layouts[call.definition.as_str()];
                let next = Frame::new(child, path, Some((call, frame)), layout);
                stack.push(next);
                continue;
            }
            frame.emit(&mut model.nodes, operations, frame.design.nodes.len());
            let done = stack.pop().unwrap();
            done.connect(stack.last(), &mut model, &mut registers);
        }
        // State occupies contiguous slots. Clocks, reset polarity and trigger
        // mode have already been checked on every connection by elaboration.
        model.signals.extend(registers);
        if forward {
            schedule(&mut model, operations)?;
        }
        Ok(model)
    }

    // The number of instances can grow exponentially even with a tiny number
    // of specializations. Estimate the whole expansion once per definition
    // before allocating the first frame, including the cost of qualified names.
    fn check_expansion(&self, symbol: &str) -> Result<(bool, Vec<&str>)> {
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
        let mut sizes = BTreeMap::<&str, Size>::new();
        let mut literals = 0usize;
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
            let mut raw = 1usize + d.nodes.len() + d.signals.len() + d.memories.len();
            let mut records = raw;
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
                match &node.op {
                    Op::Ref(name) => names = names.saturating_add(name.len()),
                    Op::Const(_) => {
                        records -= 1;
                        literals = literals.saturating_add(1);
                    }
                    _ => (),
                }
            }
            for call in &d.instances {
                let child = &sizes[call.definition.as_str()];
                records = records.saturating_add(child.records);
                raw = raw.saturating_add(child.raw);
                names = names
                    .saturating_add(child.names)
                    .saturating_add((call.name.len() + 1).saturating_mul(child.raw));
            }
            // Only the requested root reaches all the counted literals.
            // A diamond must not charge a shared descendant twice.
            let charged = if key == symbol {
                records.saturating_add(literals)
            } else {
                records
            };
            if charged > 1 << 20 || names > 64 << 20 {
                let mut err = Error::new(d.at, "E_TARGET", format!(
                    "{key}: simulation expansion exceeds 1048576 records or 64 MiB of name storage"));
                err.source = Some(d.source.clone());
                return Err(err);
            }
            sizes.insert(
                key,
                Size {
                    records,
                    raw,
                    names,
                },
            );
        }
        Ok((forward, sizes.into_keys().collect()))
    }
}

struct Size {
    // Charge every instance and reference, even when a read can be reused.
    records: usize,
    // Keep the original full expansion for the conservative path-byte bound.
    raw: usize,
    names: usize,
}

// Literal slots belong to a specialization. Read aliases are LOCAL node
// indices and must pass through each instance's own relocation table.
struct Layout<'a> {
    first_literal: Id,
    reads: Cow<'a, [Id]>,
    operations: &'a [(Id, Instruction)],
}

impl<'a> Layout<'a> {
    fn new(design: &Design, nodes: &mut Vec<Node>, fragment: Option<&'a Fragment>) -> Self {
        let first_literal = nodes.len();
        if let Some(program) = fragment {
            nodes.extend(program.literals.iter().map(|&id| design.nodes[id].clone()));
            Self {
                first_literal,
                reads: Cow::Borrowed(&program.reads),
                operations: &program.operations,
            }
        } else {
            let reads = read_aliases(design, |id| nodes.push(design.nodes[id].clone()));
            Self {
                first_literal,
                reads: Cow::Owned(reads),
                operations: &[],
            }
        }
    }
}

fn read_aliases(design: &Design, mut literal: impl FnMut(Id)) -> Vec<Id> {
    let mut reads: Vec<_> = (0..design.nodes.len()).collect();
    let mut first = HashMap::new();
    for (id, node) in design.nodes.iter().enumerate() {
        match &node.op {
            Op::Const(_) => literal(id),
            Op::Ref(name) => reads[id] = *first.entry(name.as_str()).or_insert(id),
            _ => (),
        }
    }
    // Only internal expression operands can be folded. Preserve the
    // exact source spans of drivers, instance pins and memory operations.
    let mut keep = |id: Id| reads[id] = id;
    for signal in &design.signals {
        match signal.role {
            Role::Output { drive } => keep(drive),
            Role::Let { bind } => keep(bind),
            Role::Reg { next, reset } => {
                keep(next);
                if let Some(id) = reset {
                    keep(id);
                }
            }
            _ => (),
        }
    }
    for call in &design.instances {
        for &input in call.inputs.values() {
            keep(input);
        }
    }
    for memory in &design.memories {
        keep(memory.read.address);
        if let Some(id) = memory.read.enable {
            keep(id);
        }
        if let Some(w) = &memory.write {
            keep(w.address);
            keep(w.data);
            keep(w.enable);
            if let Some(id) = w.mask {
                keep(id);
            }
        }
    }
    reads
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
    reads: &'a [Id],
    operations: &'a [(Id, Instruction)],
}

impl<'a> Frame<'a> {
    fn new(
        design: &'a Design,
        prefix: String,
        caller: Option<(&'a Instance, &Frame<'a>)>,
        layout: &'a Layout<'_>,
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
            next_literal: layout.first_literal,
            reads: &layout.reads,
            operations: layout.operations,
        }
    }

    fn emit(&mut self, nodes: &mut Vec<Node>, operations: &mut Vec<(Id, Instruction)>, end: Id) {
        for n in &self.design.nodes[self.ids.len()..end] {
            let op = match &n.op {
                Op::Ref(name) => {
                    let first = self.reads[self.ids.len()];
                    if first < self.ids.len() {
                        self.ids.push(self.ids[first]);
                        continue;
                    }
                    Op::Ref([self.prefix.as_str(), name.as_str()].concat())
                }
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
        // Flush before descending into a child. The local read aliases and
        // literal pool are already reflected in this frame's current IDs.
        while let Some((&(id, op), rest)) = self.operations.split_first() {
            if id >= end {
                break;
            }
            operations.push((self.ids[id], op.relocate(&self.ids)));
            self.operations = rest;
        }
    }

    fn connect(self, parent: Option<&Frame<'_>>, model: &mut Design, registers: &mut Vec<Signal>) {
        let first = model.memories.len();
        for source in &self.design.memories {
            let mut memory = source.clone();
            memory.name.insert_str(0, &self.prefix);
            memory.read.name.insert_str(0, &self.prefix);
            #[cfg(feature = "named-data")]
            if let Some(layout) = self.design.layouts.get(&source.read.name) {
                model
                    .layouts
                    .insert(memory.read.name.clone(), layout.clone());
            }
            memory.domain = self.roots[source.domain.as_str()].into();
            memory.read.domain = self.roots[source.read.domain.as_str()].into();
            memory.remap_ports(&self.ids);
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
                    source: [self.prefix.as_str(), source.as_str()].concat(),
                    source_at: *source_at,
                },
            };
            let target = if matches!(role, Role::Reg { .. }) {
                &mut *registers
            } else {
                &mut model.signals
            };
            target.push(Signal {
                name: [self.prefix.as_str(), s.name.as_str()].concat(),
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

/// Order the flattened expressions, including aliases for child data ports.
/// The original design, instance names and per-instance register order are
/// unchanged. Both clock modes use the resulting dependency-first model.
fn schedule(model: &mut Design, operations: &mut [(Id, Instruction)]) -> Result<()> {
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
    for signal in &mut model.signals {
        signal.role.remap(&target);
    }
    for memory in &mut model.memories {
        memory.remap_ports(&target);
    }
    for node in &mut model.nodes {
        node.op.remap(&target);
    }
    for (id, op) in operations.iter_mut() {
        *id = target[*id];
        *op = op.relocate(&target);
    }
    operations.sort_unstable_by_key(|&(id, _)| id);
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

fn add_probes(design: &mut Design, paths: &[String]) -> Result<()> {
    let index: HashMap<_, _> = design
        .signals
        .iter()
        .map(|s| (s.name.as_str(), s))
        .collect();
    let mut requested = BTreeSet::new();
    let mut taps = Vec::with_capacity(paths.len());
    for path in paths {
        if !requested.insert(path) {
            return Err(Error::new(
                design.at,
                "E_PROBE",
                format!("duplicate probe {path}"),
            ));
        }
        let signal = path
            .strip_prefix(&design.module)
            .and_then(|tail| tail.strip_prefix('.'))
            .and_then(|name| index.get(name))
            .filter(|s| s.ty != crate::ir::Type::Clock)
            .ok_or_else(|| {
                Error::new(
                    design.at,
                    "E_PROBE",
                    format!(
                        "expected a signal under {} other than a clock, got {path}",
                        design.module
                    ),
                )
            })?;
        let drive = match signal.role {
            Role::Output { drive } => drive,
            Role::Let { bind } => bind,
            _ => {
                design.nodes.push(Node {
                    at: signal.at,
                    ty: signal.ty,
                    op: Op::Ref(signal.name.clone()),
                });
                design.nodes.len() - 1
            }
        };
        taps.push(Signal {
            name: path.clone(),
            at: signal.at,
            ty: signal.ty,
            domain: signal.domain.clone(),
            role: Role::Output { drive },
        });
    }
    design.signals.extend(taps);
    Ok(())
}
