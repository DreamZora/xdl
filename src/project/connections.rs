//! Check combinational paths on specialized definitions without expanding
//! the instance tree. Each child output depends only on its reachable inputs.
use super::Build;
use crate::ir::{Design, Id, Op, Role};
use crate::{Error, Result, Span};
use std::collections::{BTreeMap, BTreeSet};
use std::fmt::Write;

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

// A path stays local to one definition. Nested steps are expanded only for
// the offending cycle, so diamonds share their witnesses.
pub(super) type Summary = BTreeMap<String, BTreeMap<String, Vec<Pin>>>;
#[derive(Clone)]
pub(super) struct Pin {
    name: String,
    at: Span,
}

struct Graph {
    pins: Vec<Pin>,
    deps: Vec<Vec<Id>>,
    inputs: BTreeSet<Id>,
    outputs: Vec<Id>,
}

impl Graph {
    fn build(d: &Design, summaries: &BTreeMap<String, Summary>) -> Self {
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
                // Old state is a source, never follow next or reset.
                Role::Reg { .. } | Role::SyncLevel { .. } | Role::InstanceOutput => (),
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
                for input in summaries[&call.definition][out].keys() {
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

    // Search one cone per output. Save one concrete route for each reachable
    // input. No recursive expansion of subinstances or repeated paths.
    fn summary(&self) -> Summary {
        let mut result = Summary::new();
        let mut parents = vec![0; self.pins.len()];
        let mut visited = vec![None; self.pins.len()];
        for &output in &self.outputs {
            let mut paths = BTreeMap::new();
            let mut stack = vec![(output, 0)];
            while let Some((id, parent)) = stack.pop() {
                if visited[id] == Some(output) {
                    continue;
                }
                visited[id] = Some(output);
                parents[id] = parent;
                if self.inputs.contains(&id) {
                    let mut path = vec![self.pins[id].clone()];
                    let mut i = id;
                    while i != output {
                        i = parents[i];
                        path.push(self.pins[i].clone());
                    }
                    path.reverse();
                    paths.insert(self.pins[id].name.clone(), path);
                }
                stack.extend(self.deps[id].iter().map(|&n| (n, id)));
            }
            result.insert(self.pins[output].name.clone(), paths);
        }
        result
    }
}

pub(super) fn check(
    build: &Build,
    d: &Design,
    path: &str,
    summaries: &mut BTreeMap<String, Summary>,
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
            summaries.insert(name.to_string(), summary);
        }
    }
    let graph = Graph::build(d, summaries);
    if let Err(cycle) =
        crate::ir::dependency_order(graph.deps.len(), |id, stack| stack.extend(&graph.deps[id]))
    {
        let pins: Vec<_> = cycle.iter().map(|&id| graph.pins[id].clone()).collect();
        let mut msg = String::from("combinational loop (reads from)");
        // An outer connection and an inner declaration have distinct spans.
        let mut todo = vec![(path.to_string(), d, pins.as_slice(), 0)];
        while let Some((prefix, design, steps, i)) = todo.pop() {
            // Series composition of shared definitions can double a path
            // at each level. Bound only the rendering, never the loop check.
            if msg.len() >= 64 * 1024 {
                msg.push_str(" -> ... (path truncated at 64 KiB)");
                break;
            }
            let pin = &steps[i];
            write!(
                msg,
                " -> {prefix}.{} ({}:{}:{})",
                pin.name, design.source, pin.at.line, pin.at.column
            )
            .unwrap();
            if i + 1 == steps.len() {
                continue;
            }
            todo.push((prefix.clone(), design, steps, i + 1));
            if let Some((name, out)) = pin.name.split_once('.') {
                let call = design.instances.iter().find(|c| c.name == name).unwrap();
                if call.outputs.contains_key(out) {
                    let (_, input) = steps[i + 1].name.split_once('.').unwrap();
                    let route = &summaries[&call.definition][out][input];
                    todo.push((
                        format!("{prefix}.{name}"),
                        &build.definitions[&call.definition].design,
                        route,
                        0,
                    ));
                }
            }
        }
        return Err(Error::new(pins[0].at, "E_COMB_LOOP", msg));
    }
    Ok(())
}
