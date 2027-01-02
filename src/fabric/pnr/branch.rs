//! Deterministic speculative routing followed by branch-local negotiation.
//! Workers read one occupancy snapshot. Only the coordinator commits paths.
use super::{
    check_bindings, place, search::TreeView, setting, Hop, Incoming, Occupancy, Search, Tree,
};
use crate::fabric::{
    pir::{Mapping, Solver},
    Edge, Layout, Wire,
};
use std::collections::{HashMap, HashSet};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::thread;

pub struct BranchRouter {
    /// Includes the calling thread.
    pub threads: usize,
}

#[derive(Debug, Default, PartialEq, Eq, serde::Serialize)]
pub struct RouteStats {
    /// Initial, still-useful edges and positive sinks from the input layout.
    pub reused_edges: usize,
    pub reused_sinks: usize,
    /// Sum of edges kept on trees undergoing conflict repair.
    pub retained_edges: usize,
    /// Includes the first search, retries and failed placement attempts.
    pub searched_sinks: usize,
    pub conflict_rounds: usize,
    pub whole_retries: usize,
    pub queue_pops: usize,
    pub visited_edges: usize,
}

impl Solver for BranchRouter {
    fn propose(&self, problem: &Mapping<'_>, seed: u64) -> Result<Layout, String> {
        self.propose_with_stats(problem, seed)
            .map(|(layout, _)| layout)
    }
}

impl BranchRouter {
    fn check(&self, problem: &Mapping<'_>) -> Result<(), String> {
        if self.threads == 0 {
            return Err("branch routing requires a positive thread count".into());
        }
        check_bindings(problem.circuit, problem.pins)?;
        let fabric = problem.fabric;
        if fabric.graph.edges.len() != fabric.device.wires as usize {
            return Err("routing graph and device wire counts differ".into());
        }
        fabric.incoming.check_graph(fabric.graph)
    }

    pub fn propose_with_stats(
        &self,
        problem: &Mapping<'_>,
        mut seed: u64,
    ) -> Result<(Layout, RouteStats), String> {
        self.check(problem)?;
        let fabric = problem.fabric;
        let mut stats = RouteStats::default();
        let mut failure = String::new();
        for _ in 0..6 {
            let sites = place::place(
                problem.circuit,
                fabric.device,
                fabric.graph,
                problem.pins,
                seed,
                Some(&fabric.incoming),
            );
            match sites.and_then(|sites| self.solve(problem, sites, None, seed, &mut stats)) {
                Ok(layout) => return Ok((layout, stats)),
                Err(reason) => failure = reason,
            }
            seed = place::mix(seed);
        }
        Err(format!("branch search budget exhausted: {failure}"))
    }

    /// Route a fixed placement. The result, like Solver::propose, still
    /// requires the independent configuration check before delivery.
    pub fn route(
        &self,
        problem: &Mapping<'_>,
        sites: Vec<usize>,
        seed: u64,
    ) -> Result<(Layout, RouteStats), String> {
        self.check(problem)?;
        let mut stats = RouteStats::default();
        let layout = self.solve(problem, sites, None, seed, &mut stats)?;
        Ok((layout, stats))
    }

    /// The caller binds prior net and switch identities to the current
    /// problem. Omit invalidated nets; supply remaining paths parent-first.
    /// Neither a failed attempt nor its rollback mutates the input layout.
    pub fn repair(
        &self,
        problem: &Mapping<'_>,
        previous: &Layout,
        seed: u64,
    ) -> Result<(Layout, RouteStats), String> {
        self.check(problem)?;
        let mut stats = RouteStats::default();
        let layout = self.solve(
            problem,
            previous.sites.clone(),
            Some(previous),
            seed,
            &mut stats,
        )?;
        Ok((layout, stats))
    }

    fn solve(
        &self,
        problem: &Mapping<'_>,
        sites: Vec<usize>,
        previous: Option<&Layout>,
        seed: u64,
        stats: &mut RouteStats,
    ) -> Result<Layout, String> {
        let fabric = problem.fabric;
        if sites.len() != problem.circuit.cells.len() {
            return Err("incomplete placement".into());
        }
        for (cell, &index) in problem.circuit.cells.iter().zip(&sites) {
            let site = fabric.device.sites.get(index).ok_or("invalid site index")?;
            for pin in cell.inputs.keys().chain(cell.outputs.keys()) {
                if !site.pins.contains_key(pin) {
                    return Err(format!("{}: missing pin {pin}", site.name));
                }
            }
        }
        let (mut usage, mut trees) =
            Occupancy::bind(fabric.graph, problem.circuit, fabric.device, &sites)?;
        let mut jobs = Vec::new();
        let mut restored = 0;
        for (i, tree) in trees.iter_mut().enumerate() {
            let mut connected = 0;
            if let Some(old) = previous.and_then(|p| p.routes.get(&tree.net)) {
                restored += 1;
                if old
                    .iter()
                    .any(|hop| fabric.incoming.disabled.contains_key(hop))
                {
                    jobs.push(i);
                    continue;
                }
                (tree.route, connected) = retain(&usage, tree, old, false)?;
                stats.reused_edges += tree.route.len();
                stats.reused_sinks += connected;
                usage.account(&tree.route, true);
            }
            if connected < tree.sinks.len() {
                jobs.push(i);
            }
        }
        if previous.is_some_and(|p| restored != p.routes.len()) {
            return Err("checkpoint contains an unknown routed net".into());
        }
        if !jobs.is_empty() || trees.iter().any(|tree| has_conflict(&usage, tree)) {
            let mut worker = Worker::new(&fabric.incoming, &usage);
            let salt = place::mix(seed);
            for &i in &jobs {
                sort_sinks(&mut trees[i], salt);
            }
            // A small publication interval limits stale proposals. It is
            // independent of thread count, including the single-thread run.
            const BATCH: usize = 8;
            let mut helpers: Vec<_> = (1..self.threads.min(jobs.len()).min(BATCH))
                .map(|_| Worker::new(&fabric.incoming, &usage))
                .collect();
            let result = jobs.chunks(BATCH).try_for_each(|batch| {
                let plans = speculate(&mut worker, &mut helpers, &usage, &trees, batch)?;
                for (i, plan) in plans {
                    let tree = &mut trees[i];
                    let route = plan?;
                    usage.account(&tree.route, false);
                    tree.route = route;
                    usage.account(&tree.route, true);
                }
                Ok(())
            });
            for helper in helpers {
                helper.record(stats);
            }
            let result =
                result.and_then(|_| negotiate(&mut worker, &mut usage, &mut trees, seed, stats));
            worker.record(stats);
            result?;
        }
        let routes = trees.into_iter().map(|t| (t.net, t.route)).collect();
        Ok(Layout { sites, routes })
    }
}

fn sort_sinks(tree: &mut Tree, salt: u64) {
    tree.sinks
        .sort_unstable_by_key(|&wire| place::mix(salt ^ u64::from(wire)));
}

fn contested(usage: &Occupancy<'_>, edge: Edge) -> bool {
    usage.wires[edge.to as usize].users > 1 || usage.conflicts(edge)
}

fn has_conflict(usage: &Occupancy<'_>, tree: &Tree) -> bool {
    tree.route
        .iter()
        .any(|&(from, index)| contested(usage, usage.graph.edges[from as usize][index]))
}

// Forward: cut invalid edges and everything below them. Backward: also
// release dangling prefixes up to (but not including) the last live fork.
fn retain(
    usage: &Occupancy<'_>,
    tree: &Tree,
    route: &[Hop],
    cut_conflicts: bool,
) -> Result<(Vec<Hop>, usize), String> {
    let graph = usage.graph;
    let mut reached = HashMap::from([(tree.source, Some(false))]);
    for &(from, index) in route {
        let edge = *graph
            .edges
            .get(from as usize)
            .and_then(|row| row.get(index))
            .ok_or_else(|| format!("net {}: unknown switch {from}.{index}", tree.net))?;
        let parent = reached.get(&from).ok_or_else(|| {
            format!(
                "net {}: disconnected or out-of-order switch at {from}",
                tree.net
            )
        })?;
        let phase = parent
            .map(|negative| negative ^ edge.invert)
            .filter(|&negative| {
                let load = &usage.wires[edge.to as usize];
                !load
                    .terminal
                    .is_some_and(|owner| owner != tree.net || negative)
                    && usage.step_cost(edge).is_some()
                    && !(cut_conflicts && contested(usage, edge))
            });
        if reached.insert(edge.to, phase).is_some() {
            return Err(format!("net {}: wire {} driven twice", tree.net, edge.to));
        }
    }
    let mut needed = HashSet::new();
    let mut connected = 0;
    for &sink in &tree.sinks {
        if reached.get(&sink) == Some(&Some(false)) {
            needed.insert(sink);
            connected += 1;
        }
    }
    let mut kept = Vec::new();
    for &(from, index) in route.iter().rev() {
        let edge = graph.edges[from as usize][index];
        if needed.contains(&edge.to) {
            kept.push((from, index));
            needed.insert(from);
        }
    }
    kept.reverse();
    Ok((kept, connected))
}

fn negotiate(
    worker: &mut Worker<'_>,
    usage: &mut Occupancy<'_>,
    trees: &mut [Tree],
    seed: u64,
    stats: &mut RouteStats,
) -> Result<(), String> {
    let mut pending = Vec::new();
    for round in 1..=32 {
        pending.clear();
        for (i, tree) in trees.iter().enumerate() {
            if usage.contested(tree) {
                pending.push(i);
            }
        }
        if pending.is_empty() {
            return Ok(());
        }
        if round == 32 {
            return Err(format!(
                "routing budget exhausted: {} nets still contest wires or settings (including net {})",
                pending.len(), trees[pending[0]].net
            ));
        }
        stats.conflict_rounds += 1;
        let salt = place::mix(seed ^ round);
        pending.sort_unstable_by_key(|&i| place::mix(salt ^ i as u64));
        usage.penalty += 12;
        for &i in &pending {
            let tree = &mut trees[i];
            // An earlier repair may already have settled the conflict.
            if !has_conflict(usage, tree) {
                continue;
            }
            let (mut kept, _) = retain(usage, tree, &tree.route, true)?;
            // A still-connected branch may pin a selector needed to escape
            // a recurring conflict. Periodically reopen that choice too.
            if round % 4 == 0 && !kept.is_empty() {
                kept.clear();
                stats.whole_retries += 1;
            }
            usage.account(&tree.route, false);
            sort_sinks(tree, salt);
            let retries = worker.retries;
            let route = worker.connect(usage, tree, &kept)?;
            if worker.retries == retries {
                stats.retained_edges += kept.len();
            }
            usage.account(&route, true);
            tree.route = route;
        }
    }
    unreachable!()
}

type Plan = (usize, Result<Vec<Hop>, String>);

// Start the largest trees first, then let each worker take the next
// available net. Only dispatch is dynamic: every plan reads the same
// snapshot and the coordinator commits in original order, including errors.
fn speculate(
    main: &mut Worker<'_>,
    helpers: &mut [Worker<'_>],
    usage: &Occupancy<'_>,
    trees: &[Tree],
    jobs: &[usize],
) -> Result<Vec<Plan>, String> {
    let count = jobs.len().min(helpers.len() + 1);
    let next = AtomicUsize::new(count);
    let partition = |worker: &mut Worker<'_>, mut rank: usize| {
        let mut plans = Vec::new();
        while let Some(&i) = jobs.get(rank) {
            let tree = &trees[i];
            plans.push((i, worker.connect(usage, tree, &tree.route)));
            rank = next.fetch_add(1, Ordering::Relaxed);
        }
        plans
    };
    if count == 1 {
        return Ok(partition(main, 0));
    }
    thread::scope(|scope| {
        let mut tasks = Vec::new();
        for (i, worker) in helpers[..count - 1].iter_mut().enumerate() {
            let task = thread::Builder::new()
                .spawn_scoped(scope, move || partition(worker, i + 1))
                .map_err(|e| format!("routing worker: {e}"))?;
            tasks.push(task);
        }
        let mut plans = partition(main, 0);
        for task in tasks {
            plans.extend(task.join().map_err(|_| "routing worker panicked")?);
        }
        plans.sort_unstable_by_key(|&(i, _)| i);
        Ok(plans)
    })
}

struct Worker<'a> {
    search: Search<'a>,
    phases: Vec<u8>,
    trunk: Vec<Wire>,
    writes: Vec<u8>,
    touched: Vec<usize>,
    searched: usize,
    retries: usize,
}

struct PrivateTree<'a> {
    usage: &'a Occupancy<'a>,
    phases: &'a [u8],
    writes: &'a [u8],
}

impl TreeView for PrivateTree<'_> {
    const SNAPSHOT: bool = true;

    fn usage(&self) -> &Occupancy<'_> {
        self.usage
    }

    fn phase(&self, wire: Wire) -> u8 {
        self.phases[wire as usize]
    }

    fn cost(&self, edge: Edge) -> Option<u32> {
        self.usage.step_cost_with(edge, self.writes)
    }
}

impl<'a> Worker<'a> {
    fn new(incoming: &'a Incoming<'a>, usage: &Occupancy<'_>) -> Self {
        let wires = usage.wires.len();
        Self {
            search: Search::new(incoming, wires),
            phases: vec![0; wires],
            trunk: Vec::new(),
            writes: usage.fixed.clone(),
            touched: Vec::new(),
            searched: 0,
            retries: 0,
        }
    }

    fn record(&self, stats: &mut RouteStats) {
        stats.searched_sinks += self.searched;
        stats.whole_retries += self.retries;
        stats.queue_pops += self.search.queue_pops;
        stats.visited_edges += self.search.visited_edges;
    }

    fn mark(&mut self, usage: &Occupancy<'_>, hops: &[Hop]) {
        for &(from, index) in hops {
            let edge = usage.graph.edges[from as usize][index];
            let inverted = self.phases[from as usize] == 2;
            self.phases[edge.to as usize] = 1 + u8::from(inverted ^ edge.invert);
            self.trunk.push(edge.to);
            for &w in usage.graph.settings(edge) {
                let addr = (w >> 1) as usize;
                if self.writes[addr] == 0 {
                    self.writes[addr] = setting(w);
                    self.touched.push(addr);
                }
            }
        }
    }

    fn connect(
        &mut self,
        usage: &Occupancy<'_>,
        tree: &Tree,
        kept: &[Hop],
    ) -> Result<Vec<Hop>, String> {
        let mut route = kept.to_vec();
        let mut priority = None;
        loop {
            self.phases[tree.source as usize] = 1;
            self.trunk.push(tree.source);
            self.mark(usage, &route);
            let mut blocked = None;
            for sink in priority.into_iter().chain(tree.sinks.iter().copied()) {
                if self.phases[sink as usize] == 1 {
                    continue;
                }
                self.searched += 1;
                let view = PrivateTree {
                    usage,
                    phases: &self.phases,
                    writes: &self.writes,
                };
                let Some(path) = self.search.branch(&view, tree.net, &self.trunk, sink) else {
                    blocked = Some(sink);
                    break;
                };
                self.mark(usage, &path);
                route.extend(path);
            }
            for wire in self.trunk.drain(..) {
                self.phases[wire as usize] = 0;
            }
            for addr in self.touched.drain(..) {
                self.writes[addr] = 0;
            }
            let Some(sink) = blocked else {
                return Ok(route);
            };
            if kept.is_empty() || priority.is_some() {
                return Err(format!(
                    "net {}: no compatible path from wire {} to wire {sink} with positive polarity",
                    tree.net, tree.source
                ));
            }
            self.retries += 1;
            // Give the blocked sink first choice of the formerly pinned selector.
            priority = Some(sink);
            route.clear();
        }
    }
}
