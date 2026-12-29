//! Check combinational paths on specialized definitions without expanding
//! the instance tree. Each child output depends only on its reachable inputs.
use super::Build;
use crate::ir::{Design, Id, Op, Role};
use crate::{Error, Result, Span};
use std::collections::{BTreeMap, BTreeSet};
use std::fmt::Write;
use std::sync::Arc;

pub(super) fn has_forward(d: &Design) -> bool {
    if d.instances.is_empty() {
        return false;
    }
    // Without forward or self references source order proves acyclicity.
    let starts: BTreeMap<_, _> = d
        .instances
        .iter()
        .map(|i| (i.name.as_str(), i.node_start))
        .collect();
    d.nodes.iter().enumerate().any(|(id, n)| match &n.op {
        Op::Ref(name) => name
            .split_once('.')
            .is_some_and(|(inst, _)| id < starts[inst]),
        _ => false,
    })
}

#[derive(Debug)]
struct Pin {
    name: String,
    at: Span,
}

// Each reachable pin occurs at most once per output. A chain shared by
// many inputs must not be copied into every input/output pair.
#[derive(Debug, Default)]
struct Cone {
    steps: Vec<(Id, usize)>, // local pin, parent step towards the output
    inputs: BTreeMap<String, usize>,
}

pub(super) type Summaries = BTreeMap<String, Arc<Summary>>;

// Estimate retained payload, not the allocator's resident pages. Charge
// map entries for their keys, values and a share of node overhead. Never
// trim the working graph or a diagnostic to fit this optional cache.
const BUDGET: usize = 256 * 1024;

pub(super) fn bound(summaries: &mut Summaries, build: &Build) {
    let mut remaining = BUDGET;
    for key in &build.order {
        if let Some(summary) = summaries.get(key) {
            let charge = summary.weight.saturating_add(key.capacity());
            // A cycle route through a cached parent needs every child.
            // Children have already been admitted or dropped in postorder.
            if charge <= remaining
                && build.definitions[key]
                    .design
                    .instances
                    .iter()
                    .all(|call| summaries.contains_key(&call.definition))
            {
                remaining -= charge;
            } else {
                summaries.remove(key);
            }
        }
    }
}

#[derive(Debug)]
pub(super) struct Summary {
    weight: usize,
    pins: Vec<Pin>,
    outputs: BTreeMap<String, Cone>,
}

impl Summary {
    // Materialize only the route actually needed by a cycle diagnostic.
    fn route(&self, output: &str, input: &str) -> Vec<&Pin> {
        let cone = &self.outputs[output];
        let mut step = cone.inputs[input];
        let mut path = vec![];
        loop {
            let (pin, parent) = cone.steps[step];
            path.push(&self.pins[pin]);
            if step == 0 {
                break;
            }
            step = parent;
        }
        path.reverse();
        path
    }
}

struct Graph {
    pins: Vec<Pin>,
    deps: Vec<Vec<Id>>,
    inputs: BTreeSet<Id>,
    outputs: Vec<Id>,
}

impl Graph {
    fn build(d: &Design, summaries: &Summaries) -> Self {
        let mut pins = vec![];
        let mut inputs = BTreeSet::new();
        let mut outputs = vec![];
        let mut bindings = vec![];
        for signal in &d.signals {
            let id = pins.len();
            match signal.role {
                Role::Input => {
                    inputs.insert(id);
                }
                Role::Output { drive } => {
                    outputs.push(id);
                    bindings.push((id, drive));
                }
                Role::Let { bind } => bindings.push((id, bind)),
                Role::Memory { index } => {
                    let read = &d.memories[index].read;
                    if read.mode == crate::ir::ReadMode::Now {
                        bindings.push((id, read.address));
                    }
                }
                // Old state is a source, never follow next or reset.
                Role::Reg { .. }
                | Role::SyncLevel { .. }
                | Role::Released
                | Role::InstanceOutput => (),
            }
            pins.push(Pin {
                name: signal.name.clone(),
                at: signal.at,
            });
        }
        for call in &d.instances {
            for (pin, &root) in &call.inputs {
                bindings.push((pins.len(), root));
                pins.push(Pin {
                    name: format!("{}.{pin}", call.name),
                    at: d.nodes[root].at,
                });
            }
        }
        let ids: BTreeMap<_, _> = pins
            .iter()
            .enumerate()
            .map(|(id, p)| (p.name.as_str(), id))
            .collect();
        let mut deps = vec![vec![]; pins.len()];
        let mut stack = vec![];
        for (target, root) in bindings {
            stack.push(root);
            while let Some(id) = stack.pop() {
                let op = &d.nodes[id].op;
                if let Op::Ref(name) = op {
                    deps[target].push(ids[name.as_str()]);
                }
                stack.extend(op.operands());
            }
        }
        for call in &d.instances {
            for (out, wire) in &call.outputs {
                let target = ids[wire.as_str()];
                for input in summaries[&call.definition].outputs[out].inputs.keys() {
                    deps[target].push(ids[format!("{}.{input}", call.name).as_str()]);
                }
            }
        }
        Self {
            pins,
            deps,
            inputs,
            outputs,
        }
    }

    fn summary(self) -> Summary {
        let mut outputs = BTreeMap::new();
        let mut visited = vec![None; self.pins.len()];
        let mut weight =
            256usize.saturating_add(self.pins.capacity().saturating_mul(size_of::<Pin>()));
        for pin in &self.pins {
            weight = weight.saturating_add(pin.name.capacity());
        }
        for output in self.outputs {
            let mut cone = Cone::default();
            let mut stack = vec![(output, 0)];
            while let Some((id, parent)) = stack.pop() {
                if visited[id] == Some(output) {
                    continue;
                }
                visited[id] = Some(output);
                let step = cone.steps.len();
                cone.steps.push((id, parent));
                if self.inputs.contains(&id) {
                    weight = weight
                        .saturating_add(96)
                        .saturating_add(self.pins[id].name.len());
                    cone.inputs.insert(self.pins[id].name.clone(), step);
                }
                stack.extend(self.deps[id].iter().map(|&n| (n, step)));
            }
            weight = weight
                .saturating_add(160)
                .saturating_add(self.pins[output].name.len())
                .saturating_add(
                    cone.steps
                        .capacity()
                        .saturating_mul(size_of::<(Id, usize)>()),
                );
            outputs.insert(self.pins[output].name.clone(), cone);
        }
        Summary {
            weight,
            pins: self.pins,
            outputs,
        }
    }
}

pub(super) fn check(
    build: &Build,
    d: &Design,
    path: &str,
    summaries: &mut Summaries,
) -> Result<()> {
    // Only compute summaries for the fan-in of a forward reference. Include
    // previously checked, cached children in this bottom-up traversal.
    let mut pending: Vec<_> = d
        .instances
        .iter()
        .map(|c| (c.definition.as_str(), false))
        .collect();
    while let Some((name, done)) = pending.pop() {
        if summaries.contains_key(name) {
            continue;
        }
        let child = &build.definitions[name].design;
        if !done {
            pending.push((name, true));
            pending.extend(
                child
                    .instances
                    .iter()
                    .map(|c| (c.definition.as_str(), false)),
            );
        } else {
            let summary = Graph::build(child, summaries).summary();
            summaries.insert(name.to_string(), Arc::new(summary));
        }
    }
    let graph = Graph::build(d, summaries);
    if let Err(cycle) =
        crate::ir::dependency_order(graph.deps.len(), |id, stack| stack.extend(&graph.deps[id]))
    {
        let at = graph.pins[cycle[0]].at;
        let pins: Vec<_> = cycle.iter().map(|&id| &graph.pins[id]).collect();
        let mut msg = String::from("combinational loop (reads from)");
        let mut child_pin = None;
        // An outer connection and an inner declaration have distinct spans.
        let mut todo = vec![(path.to_string(), d, pins, 0)];
        while let Some((prefix, design, steps, i)) = todo.pop() {
            // Series composition of shared definitions can double a path
            // at each level. Bound only the rendering, never the loop check.
            if msg.len() >= 64 * 1024 {
                msg.push_str(" -> ... (path truncated at 64 KiB)");
                break;
            }
            let pin = steps[i];
            if design.source != d.source {
                child_pin.get_or_insert((&design.source, pin.at));
            }
            write!(
                msg,
                " -> {prefix}.{} ({}:{}:{})",
                pin.name, design.source, pin.at.line, pin.at.column
            )
            .unwrap();
            if i + 1 == steps.len() {
                continue;
            }
            let next = steps[i + 1];
            todo.push((prefix.clone(), design, steps, i + 1));
            if let Some((name, out)) = pin.name.split_once('.') {
                let call = design.instances.iter().find(|c| c.name == name).unwrap();
                if call.outputs.contains_key(out) {
                    let (_, input) = next.name.split_once('.').unwrap();
                    let route = summaries[&call.definition].route(out, input);
                    todo.push((
                        format!("{prefix}.{name}"),
                        &build.definitions[&call.definition].design,
                        route,
                        0,
                    ));
                }
            }
        }
        let mut error = Error::new(at, "E_COMB_LOOP", msg);
        if let Some((file, pin)) = child_pin {
            error = error.related(file, pin);
        }
        return Err(error);
    }
    Ok(())
}
