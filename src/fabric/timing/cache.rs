//! Only a checked, published in-process implementation may seed the next
//! analysis. The device and physical controls remain pinned by the caller.
use super::{
    analyze_bound, is_clock, scenarios, Circuit, Device, Graph, Layout, Path, TimingIr, Wiring,
};
use serde::Deserialize;
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};

pub struct TimingCache {
    circuit: Circuit,
    layout: Layout,
    report: Value,
}

impl TimingCache {
    /// Capture only the output of analyze_bound or analyze_incremental. Never
    /// construct a cache by deserializing a checkpoint or a report file.
    pub fn capture(circuit: &Circuit, layout: &Layout, analysis: &Value) -> Self {
        Self {
            circuit: circuit.clone(),
            layout: layout.clone(),
            report: analysis.clone(),
        }
    }

    /// For placement only. A changed anonymous table name is harmless if
    /// every driver, load and pin of the ordered circuit still corresponds.
    /// This does not authorize reuse of timing paths named in the report.
    pub(in crate::fabric) fn lut_renames<'a>(
        &'a self,
        current: &'a Circuit,
    ) -> Option<BTreeMap<&'a str, &'a str>> {
        let prior = &self.circuit.cells;
        let cells = &current.cells;
        if prior.len() != cells.len() {
            return None;
        }
        let anonymous = |name: &str| {
            name.strip_prefix("$lut").is_some_and(|suffix| {
                !suffix.is_empty() && suffix.bytes().all(|c| c.is_ascii_digit())
            })
        };
        let mut renamed = BTreeMap::new();
        for (a, b) in prior.iter().zip(cells) {
            if a.kind != b.kind
                || a.inputs != b.inputs
                || a.outputs != b.outputs
                || a.params.len() != b.params.len()
            {
                return None;
            }
            if a.name != b.name {
                if a.kind != "lut" || !anonymous(&a.name) || !anonymous(&b.name) {
                    return None;
                }
                renamed.insert(b.name.as_str(), a.name.as_str());
            }
        }
        Some(renamed)
    }

    // Path and arc indices in the report refer to this exact ordered circuit.
    // Swapping data sources at a terminal does not reorder combinational
    // cells. Rewiring a gate or changing a clock can, so rebuild in full.
    fn same_graph(&self, circuit: &Circuit) -> bool {
        self.circuit.cells.len() == circuit.cells.len()
            && self.circuit.cells.iter().zip(&circuit.cells).all(|(a, b)| {
                a.name == b.name
                    && a.kind == b.kind
                    && a.inputs.keys().eq(b.inputs.keys())
                    && (a.inputs == b.inputs
                        || (!super::combinational(a)
                            && a.inputs.iter().all(|(pin, net)| {
                                !is_clock(pin) && pin != "ARST" || b.inputs[pin] == *net
                            })))
                    && a.outputs == b.outputs
                    && a.params.len() == b.params.len()
            })
    }

    // The checked placement and routes are identical here. Only parameter
    // writes can have changed a configuration-dependent timing arc.
    fn changed_condition(&self, device: &Device, circuit: &Circuit, bindings: &Value) -> bool {
        let relevant: BTreeSet<_> = bindings["scenarios"]["corners"]
            .as_object()
            .into_iter()
            .flat_map(|map| map.values())
            .flat_map(|c| c["clock_edges"].as_array().into_iter().flatten())
            .filter_map(|edge| edge["bit"].as_u64().map(|b| b as u32))
            .collect();
        // A selected backup can depend on a configuration bit even when
        // that bit is not a clock_edges condition. Recheck its physical
        // path, capacity and alternate input delays on parameter changes.
        let backup = self.report["scenarios"]["network"]
            .get("backup_roots")
            .is_some();
        if relevant.is_empty() && !backup {
            return false;
        }
        for ((a, b), &id) in self
            .circuit
            .cells
            .iter()
            .zip(&circuit.cells)
            .zip(&self.layout.sites)
        {
            if backup && a.params != b.params {
                return true;
            }
            for (i, (old, new)) in a.params.iter().zip(&b.params).enumerate() {
                if old != new
                    && device.sites[id].params[i]
                        .iter()
                        .any(|write| relevant.contains(&(write >> 1)))
                {
                    return true;
                }
            }
        }
        false
    }
}

pub(super) struct Reuse<'a> {
    pub prior: &'a TimingCache,
    pub rerouted: bool,
    pub reused_paths: usize,
    pub reused_corners: Vec<String>,
}

pub(super) type SavedPaths<'a> = BTreeMap<(usize, &'a str), Vec<Path<'a>>>;

impl<'a> Reuse<'a> {
    pub fn report(&self) -> &'a Value {
        &self.prior.report
    }

    // Follow all inputs through combinational cells, not just the branch
    // that previously won a longest-path comparison. Sequential data pins
    // end propagation. A changed clock conservatively reopens every check.
    pub fn unaffected(
        &mut self,
        circuit: &Circuit,
        wiring: &Wiring<'_>,
    ) -> Result<SavedPaths<'a>, String> {
        let selected: BTreeSet<_> = self
            .prior
            .layout
            .routes
            .iter()
            .flat_map(|(&net, hops)| hops.iter().map(move |&hop| (net, hop)))
            .collect();
        let mut dirty = vec![false; wiring.routes.len()];
        let mut readers = vec![Vec::new(); circuit.cells.len()];
        let mut queue = Vec::new();
        for (id, route) in wiring.routes.iter().enumerate() {
            readers[route.from].push(id);
            // For the same root and load, every hop being on the old tree
            // proves it is the same path (one predecessor per driven wire).
            if self.prior.circuit.cells[route.to].inputs[route.to_pin] != route.net
                || wiring.paths[id]
                    .iter()
                    .any(|&hop| !selected.contains(&(route.net, hop)))
            {
                if is_clock(route.to_pin) {
                    return Ok(BTreeMap::new());
                }
                dirty[id] = true;
                queue.push(route.to);
            }
        }
        let mut visited = vec![false; readers.len()];
        while let Some(index) = queue.pop() {
            if visited[index] || !super::combinational(&circuit.cells[index]) {
                continue;
            }
            visited[index] = true;
            for &id in &readers[index] {
                dirty[id] = true;
                queue.push(wiring.routes[id].to);
            }
        }
        let mut paths = SavedPaths::new();
        let rows = self.report()["paths"]
            .as_array()
            .ok_or("missing prior timing paths")?;
        for row in rows {
            let path = Path::deserialize(row).map_err(|e| e.to_string())?;
            if !dirty[wiring.sinks[path.to][path.to_pin]] {
                paths.entry((path.to, path.to_pin)).or_default().push(path);
                self.reused_paths += 1;
            }
        }
        Ok(paths)
    }
}

fn path_count(report: &Value) -> usize {
    report["paths"].as_array().map_or(0, Vec::len)
}

fn stats(report: &Value, reason: &str, reused: usize, corners: &[String]) -> Value {
    let recomputed = report["scenarios"]["corners"]
        .as_object()
        .into_iter()
        .flat_map(|c| c.keys())
        .filter(|name| !corners.contains(name))
        .collect::<Vec<_>>();
    let total = path_count(report);
    let unchanged = total == reused && recomputed.is_empty() && reason == "unchanged";
    json!({
        "action":if unchanged {"reuse"} else {"recompute"},
        "reason":reason,
        "reused_paths":reused, "recomputed_paths":total-reused,
        "reused_corners":corners, "recomputed_corners":recomputed
    })
}

/// Use only after physical verification. The caller must withhold prior on
/// any change to the device, pin constraints, clock plan or timing budgets.
/// The side report counts ideal-reference paths and propagated corners
/// separately; it never changes the timing report itself.
pub fn analyze_incremental(
    device: &Device,
    graph: &Graph,
    circuit: &Circuit,
    layout: &Layout,
    constraints: &TimingIr,
    bindings: &Value,
    prior: Option<&TimingCache>,
) -> Result<(Value, Value), String> {
    let cold = |reason| {
        let analysis = analyze_bound(device, graph, circuit, layout, constraints, bindings)?;
        let work = stats(&analysis, reason, 0, &[]);
        Ok((analysis, work))
    };
    let Some(previous) = prior else {
        return cold("initial");
    };
    if !previous.same_graph(circuit) {
        return cold("topology");
    }
    if previous.layout.sites != layout.sites {
        return cold("placement");
    }
    let mut reuse = Reuse {
        prior: previous,
        rerouted: previous.layout.routes != layout.routes
            || previous
                .circuit
                .cells
                .iter()
                .zip(&circuit.cells)
                .any(|(a, b)| a.inputs != b.inputs),
        reused_paths: 0,
        reused_corners: Vec::new(),
    };
    if !reuse.rerouted {
        reuse.reused_paths = path_count(&previous.report);
        let corners = bindings["scenarios"]["corners"].as_object();
        if !previous.changed_condition(device, circuit, bindings) {
            let names = corners
                .into_iter()
                .flat_map(|map| map.keys().cloned())
                .collect::<Vec<_>>();
            let work = stats(&previous.report, "unchanged", reuse.reused_paths, &names);
            return Ok((previous.report.clone(), work));
        }
    }
    let result = scenarios::analyze_with_reuse(
        device,
        graph,
        circuit,
        layout,
        constraints,
        bindings,
        Some(&mut reuse),
    )?;
    let reason = if reuse.rerouted {
        "routes"
    } else if result["scenarios"]["corners"]
        .as_object()
        .is_some_and(|map| map.len() == reuse.reused_corners.len())
    {
        "unchanged"
    } else {
        "condition"
    };
    let work = stats(&result, reason, reuse.reused_paths, &reuse.reused_corners);
    Ok((result, work))
}

#[cfg(test)]
mod tests {
    use super::{Circuit, TimingCache};
    use crate::fabric::{Cell, Layout};
    use serde_json::Value;
    use std::collections::BTreeMap;

    #[test]
    fn table_numbers_may_change_but_the_driver_load_bijection_may_not() {
        let port = |name: &str, net| Cell {
            kind: "input".into(),
            name: name.into(),
            outputs: [("O".into(), net)].into(),
            ..Cell::default()
        };
        let source = Circuit {
            cells: vec![
                port("a", 0),
                port("b", 1),
                Cell {
                    kind: "lut".into(),
                    name: "$lut5".into(),
                    params: vec![0, 1, 1, 0],
                    inputs: [("I0".into(), 0), ("I1".into(), 1)].into(),
                    outputs: [("O".into(), 2)].into(),
                },
                Cell {
                    kind: "output".into(),
                    name: "q".into(),
                    inputs: [("I".into(), 2)].into(),
                    ..Cell::default()
                },
            ],
        };
        let cache = TimingCache::capture(
            &source,
            &Layout {
                sites: vec![0, 1, 2, 3],
                routes: BTreeMap::new(),
            },
            &Value::Null,
        );
        let mut changed = source.clone();
        changed.cells[2].params[2] = 0;
        changed.cells[2].name = "$lut6".into();
        assert_eq!(cache.lut_renames(&changed).unwrap()["$lut6"], "$lut5");
        assert!(!cache.same_graph(&changed));
        for (index, name) in [(0, "b"), (2, "$lut6$copy"), (2, "source"), (3, "result")] {
            let mut bad = changed.clone();
            bad.cells[index].name = name.into();
            assert!(cache.lut_renames(&bad).is_none());
        }
        changed.cells[2].inputs.insert("I0".into(), 1);
        assert!(cache.lut_renames(&changed).is_none());
    }
}
