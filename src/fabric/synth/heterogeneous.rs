//! Schema 2: enumerate cuts, then cover the live cones with actual
//! tables, trees and fixed gates. Counts guide selection; shared resources,
//! reachability and configuration conflicts are checked on the physical graph.
use super::lut::{repack, Cut, Network};
use super::{registered, tree, Cell, Circuit, Device, Net};
use crate::fabric::{DFF, SAMPLED};
use std::collections::{btree_map::Entry, BTreeMap, BTreeSet, HashMap};
use std::rc::Rc;

// Search and storage budgets, not bounds on device or design arity.
const CUTS_PER_NET: usize = 12;
const MAX_COVERS: usize = 16;
const ROW_BUDGET: usize = 1 << 25;

#[derive(Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
enum Mode<'d> {
    Fixed(&'d str),
    Tree(&'d str, usize),
    Table(usize), // physical rows, including unused address pins
}

impl Mode<'_> {
    fn rows(self) -> usize {
        match self {
            Self::Fixed(_) => 0,
            Self::Table(rows) | Self::Tree(_, rows) => rows,
        }
    }
}

#[derive(Default)]
struct Library<'d> {
    supply: BTreeMap<Mode<'d>, usize>,
    fixed: HashMap<Vec<u8>, &'d str>,
    fixed_sizes: BTreeSet<usize>,
    trees: BTreeMap<Mode<'d>, tree::Shape>,
    arity: usize,
    registers: registered::Inventory,
}

impl<'d> Library<'d> {
    fn read(device: &'d Device) -> Result<Self, String> {
        let mut library = Self::default();
        for site in &device.sites {
            if let Some(edge) = DFF.iter().position(|&k| k == site.kind) {
                library.registers.standalone[edge] += 1;
                continue;
            }
            if let Some(edge) = SAMPLED.iter().position(|&k| k == site.kind) {
                let rows = site.params.len();
                if !rows.is_power_of_two() {
                    return Err(format!(
                        "{}: invalid registered row count {rows}",
                        site.name
                    ));
                }
                library.arity = library.arity.max(rows.ilog2() as usize);
                library.registers.add(edge, rows);
                continue;
            }
            if site.kind.starts_with("table_tree:") {
                let mode = Mode::Tree(&site.kind, site.params.len());
                if let Entry::Vacant(entry) = library.trees.entry(mode) {
                    let shape = tree::Shape::read(site)?;
                    // One step past the search budget lets through() report
                    // truncation before trying to allocate a dense cut.
                    let limit = shape.arity.min(ROW_BUDGET.ilog2() as usize + 1);
                    library.arity = library.arity.max(limit);
                    entry.insert(shape);
                }
                *library.supply.entry(mode).or_default() += 1;
                continue;
            }
            let (mode, rows) = if site.kind == "lut" {
                let rows = site.params.len();
                (Mode::Table(rows), rows)
            } else if let Some(bits) = site.kind.strip_prefix("truth:") {
                if !site.params.is_empty() || !bits.bytes().all(|b| matches!(b, b'0' | b'1')) {
                    return Err(format!("{}: invalid fixed truth", site.name));
                }
                let name = site.kind.as_str();
                library.fixed_sizes.insert(bits.len());
                library
                    .fixed
                    .entry(bits.bytes().map(|b| b - b'0').collect())
                    .or_insert(name);
                (Mode::Fixed(name), bits.len())
            } else {
                continue;
            };
            if !rows.is_power_of_two() {
                return Err(format!("{}: invalid truth row count {rows}", site.name));
            }
            library.arity = library.arity.max(rows.ilog2() as usize);
            *library.supply.entry(mode).or_default() += 1;
        }
        Ok(library)
    }

    fn tables(&self, cut: &Cut, exact: bool) -> impl Iterator<Item = Mode<'d>> + '_ {
        let first = Mode::Table(cut.table.len());
        let last = if exact {
            first
        } else {
            Mode::Table(usize::MAX)
        };
        self.supply.range(first..=last).map(|(&mode, _)| mode)
    }

    fn fixed_match(&self, cut: &Cut, mut reserve: impl FnMut(usize) -> bool) -> Option<Fixed<'d>> {
        if !self.fixed_sizes.contains(&cut.table.len()) {
            return None;
        }
        if let Some(&name) = self.fixed.get(&cut.table) {
            return Some(Fixed { name, swap: None });
        }
        // Match each distinct transposition against the complete truth table.
        // Rewire the selected inputs only; the physical truth never changes.
        let mut swapped = Vec::new();
        for a in 0..cut.pins.len() {
            for b in a + 1..cut.pins.len() {
                if !reserve(cut.table.len()) {
                    return None;
                }
                swapped.clone_from(&cut.table);
                let (low, high) = (1usize << a, 1usize << b);
                for row in 0..swapped.len() {
                    if row & (low | high) == low {
                        swapped.swap(row, row ^ low ^ high);
                    }
                }
                if let Some(&name) = self.fixed.get(&swapped) {
                    return Some(Fixed {
                        name,
                        swap: Some((a, b)),
                    });
                }
            }
        }
        None
    }
}

struct Fixed<'d> {
    name: &'d str,
    swap: Option<(usize, usize)>,
}

// Tree estimates do not count sharing; each final cover visits a net only once.
#[derive(Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
struct Estimate {
    blocked: bool,
    cells: usize,
    depth: usize,
}

struct Choice<'d> {
    trees: BTreeMap<Mode<'d>, tree::Plan>,
    fixed: Option<Fixed<'d>>,
    cut: Rc<Cut>,
    estimate: Estimate,
    table: bool,
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum Frontier {
    General,
    Exact,
    Reserved,
    Direct,
    Feedback,
}

struct Search<'d> {
    tree_budget: usize,
    rows: usize,
    truncated: bool,
    frontier: Frontier,
    choices: Vec<Vec<Choice<'d>>>,
}

impl<'d> Search<'d> {
    fn grow(gates: &[Option<Rc<Cut>>], library: &Library<'d>) -> Self {
        Self {
            choices: Vec::with_capacity(gates.len()),
            rows: ROW_BUDGET,
            tree_budget: ROW_BUDGET,
            frontier: Frontier::General,
            truncated: false,
        }
        .enumerate(gates, library, None)
    }

    fn enumerate(
        mut self,
        gates: &[Option<Rc<Cut>>],
        library: &Library<'d>,
        reserved: Option<(&[bool], usize)>,
    ) -> Self {
        self.choices.clear();
        for (net, gate) in gates.iter().enumerate() {
            let min_rows = reserved.map_or(0, |(roots, size)| if roots[net] { 0 } else { size });
            let options = match gate {
                None => Vec::new(),
                Some(gate) => self.expand(Rc::clone(gate), library, min_rows),
            };
            self.choices.push(options);
        }
        self
    }

    fn expand(&mut self, gate: Rc<Cut>, library: &Library<'d>, min_rows: usize) -> Vec<Choice<'d>> {
        let mut cuts = vec![Rc::clone(&gate)];
        let mut truncated = false;
        let mut reserve = |rows: usize| {
            if rows > self.rows {
                truncated = true;
                return false;
            }
            self.rows -= rows;
            true
        };
        let add = |cuts: &mut Vec<Rc<Cut>>, cut: Cut| {
            if !cuts.iter().any(|old| **old == cut) {
                cuts.push(Rc::new(cut));
            }
        };
        // For each direct child, either stop at that wire or cross one of
        // its cuts. Intermediate equations need not have a matching site:
        // a fixed NAND can absorb an AND that is not available separately.
        for &input in gate.pins.iter().rev() {
            for i in 0..cuts.len() {
                if !cuts[i].pins.contains(&input) {
                    continue;
                }
                for child in &self.choices[input] {
                    let merged = cuts[i].through(input, &child.cut, library.arity, &mut reserve);
                    if let Some(cut) = merged {
                        add(&mut cuts, cut);
                    }
                }
            }
        }
        // The two-input basis crosses the higher net first. If it fits
        // alongside the lower one, the loop above has already tried the
        // pair. Otherwise the lower cut must be a subset of the upper one.
        if let [lo, hi] = gate.pins[..] {
            for upper in &self.choices[hi] {
                if upper.cut.pins.len() != library.arity || upper.cut.pins.contains(&lo) {
                    continue;
                }
                for lower in &self.choices[lo] {
                    if let Some(cut) = gate.on_shared_boundary(&lower.cut, &upper.cut, &mut reserve)
                    {
                        add(&mut cuts, cut);
                    }
                }
            }
        }
        let mut options: Vec<_> = cuts
            .into_iter()
            .map(|cut| {
                let mut trees = BTreeMap::new();
                for (&mode, shape) in &library.trees {
                    if let Some(plan) = shape.fit(&cut, &mut self.tree_budget) {
                        trees.insert(mode, plan);
                    }
                    if self.tree_budget == 0 {
                        self.truncated = true;
                        break;
                    }
                }
                // In the reserved and direct covers, leave small gates for the
                // actual consumers instead of assuming every subterm can use one.
                let fixed = if cut.table.len() < min_rows {
                    None
                } else if self.frontier != Frontier::General {
                    library
                        .fixed
                        .get(&cut.table)
                        .map(|&name| Fixed { name, swap: None })
                } else {
                    library.fixed_match(&cut, &mut reserve)
                };
                // If only primary, state and hard outputs reach a LUT, it
                // cannot absorb a cut that still depends on another gate.
                let table = !matches!(self.frontier, Frontier::Direct | Frontier::Feedback)
                    || cut.pins.iter().all(|&pin| self.choices[pin].is_empty());
                let mut estimate = Estimate {
                    blocked: trees.is_empty()
                        && fixed.is_none()
                        && (!table
                            || library
                                .tables(&cut, self.frontier != Frontier::General)
                                .next()
                                .is_none()),
                    cells: 1,
                    depth: 1,
                };
                for &pin in &cut.pins {
                    if let Some(child) = self.choices[pin].first() {
                        estimate.blocked |= child.estimate.blocked;
                        estimate.cells = estimate.cells.saturating_add(child.estimate.cells);
                        estimate.depth = estimate.depth.max(1 + child.estimate.depth);
                    }
                }
                Choice {
                    cut,
                    estimate,
                    table,
                    trees,
                    fixed,
                }
            })
            .collect();
        self.truncated |= truncated;
        options.sort_by_key(|c| (c.estimate, c.cut.pins.len()));
        if options.len() > CUTS_PER_NET {
            self.truncated = true;
            // Keep the primitive boundary even when larger cuts dominate
            // the tree estimate. A scarce large site may be needed elsewhere.
            let raw = options
                .iter()
                .position(|o| Rc::ptr_eq(&gate, &o.cut))
                .unwrap();
            if raw >= CUTS_PER_NET {
                options.swap(raw, CUTS_PER_NET - 1);
            }
            options.truncate(CUTS_PER_NET);
        }
        options
    }
}

#[derive(Clone, Copy)]
enum Preference {
    Compact,
    Shallow,
    Fixed,
    Target(usize),
}

impl Preference {
    fn label(self) -> String {
        match self {
            Self::Compact => "compact".into(),
            Self::Shallow => "shallow".into(),
            Self::Fixed => "fixed".into(),
            Self::Target(rows) => format!("cut-{}", rows.ilog2()),
        }
    }

    fn rank(self, choice: &Choice, rows: usize) -> (bool, usize, usize, usize) {
        let Estimate { cells, depth, .. } = choice.estimate;
        match self {
            Self::Compact => (false, cells, depth, rows),
            Self::Fixed => (rows != 0, cells, depth, rows),
            Self::Shallow => (false, depth, cells, rows),
            Self::Target(goal) => (
                choice.cut.table.len() > goal,
                cells,
                depth,
                rows.abs_diff(goal),
            ),
        }
    }
}

#[derive(PartialEq, Eq)]
struct Pick<'d> {
    net: Net,
    index: usize,
    mode: Mode<'d>,
}

impl<'d> Search<'d> {
    fn select(
        &self,
        cells: &[Cell],
        library: &Library<'d>,
        pref: Preference,
    ) -> Result<Vec<Pick<'d>>, String> {
        let mut needed = vec![false; self.choices.len()];
        for &net in cells.iter().flat_map(|c| c.inputs.values()) {
            needed[net] = true;
        }
        let mut supply = library.supply.clone();
        let mut picks = Vec::new();
        for (net, options) in self.choices.iter().enumerate().rev() {
            if !needed[net] || options.is_empty() {
                continue;
            }
            let mut best = None;
            for (index, option) in options.iter().enumerate() {
                if option.estimate.blocked {
                    continue;
                }
                for mode in option
                    .fixed
                    .as_ref()
                    .map(|f| Mode::Fixed(f.name))
                    .into_iter()
                    .chain(
                        library
                            .tables(&option.cut, self.frontier != Frontier::General)
                            .filter(|_| option.table),
                    )
                    .chain(option.trees.keys().copied())
                {
                    // A new fixed-pin permutation must not evict an existing
                    // programmable cover when only the latter can be routed.
                    let swapped = matches!(mode, Mode::Fixed(_))
                        && option.fixed.as_ref().is_some_and(|f| f.swap.is_some());
                    let key = (
                        supply[&mode] == 0,
                        swapped && !matches!(pref, Preference::Fixed),
                        pref.rank(option, mode.rows()),
                        index,
                        mode,
                    );
                    best = Some(best.map_or(key, |old| key.min(old)));
                }
            }
            let Some((_, _, _, index, mode)) = best else {
                let reason = if self.truncated {
                    "cut search budget reached"
                } else if library.trees.is_empty() {
                    "no matching table or fixed truth"
                } else {
                    "no matching table, tree or fixed truth"
                };
                return Err(format!("logic net {net}: {reason}"));
            };
            let count = supply.get_mut(&mode).unwrap();
            *count = count.saturating_sub(1);
            for &pin in &options[index].cut.pins {
                needed[pin] = true;
            }
            picks.push(Pick { net, index, mode });
        }
        picks.reverse();
        Ok(picks)
    }

    fn materialize(&self, cells: &[Cell], picks: &[Pick<'d>]) -> Circuit {
        let mut result = cells.to_vec();
        for pick in picks {
            let choice = &self.choices[pick.net][pick.index];
            let cut = &choice.cut;
            let cell = match pick.mode {
                Mode::Tree(name, _) => choice.trees[&pick.mode].cell(cut, pick.net, name),
                Mode::Fixed(name) => {
                    let mut cell = cut.cell(pick.net, name, Vec::new());
                    if let Some((a, b)) = choice.fixed.as_ref().unwrap().swap {
                        cell.inputs.insert(format!("I{a}"), cut.pins[b]);
                        cell.inputs.insert(format!("I{b}"), cut.pins[a]);
                    }
                    cell
                }
                Mode::Table(rows) => {
                    cut.cell(pick.net, "lut", cut.table.repeat(rows / cut.table.len()))
                }
            };
            result.push(cell);
        }
        repack(result, self.choices.len())
    }
}

// Charge each sampled table as well as the padded physical rows in the
// combinational part. Alternatives share a single materialization budget.
fn after_cover(roots: &[Cell], picks: &[Pick<'_>], remaining: usize) -> Option<usize> {
    roots
        .iter()
        .filter(|c| SAMPLED.contains(&c.kind.as_str()))
        .map(|c| c.params.len())
        .chain(picks.iter().map(|p| p.mode.rows()))
        .try_fold(remaining, |rows, count| rows.checked_sub(count))
}

pub(super) fn covers(logic: Network, device: &Device) -> Result<Vec<(String, Circuit)>, String> {
    let library = Library::read(device)?;
    let (cells, gates) = logic.live();
    let mut search = Search::grow(&gates, &library);
    let mut preferences = vec![
        Preference::Compact,
        Preference::Shallow,
        Preference::Target(4),
    ];
    for &mode in library.supply.keys() {
        if let Mode::Table(rows) = mode {
            if rows != 4 {
                preferences.push(Preference::Target(rows));
            }
        }
    }
    if !library.fixed.is_empty() {
        preferences.push(Preference::Fixed);
    }
    let mut covers = Vec::new();
    let mut remaining = ROW_BUDGET;
    let realizable = |net: Net| {
        search.choices[net]
            .first()
            .is_none_or(|c| !c.estimate.blocked)
    };
    let sampled = library
        .registers
        .sampled(&cells, &mut remaining, |d, max_rows| {
            let cut = search.choices[d]
                .iter()
                .filter(|c| {
                    c.cut.table.len() <= max_rows && c.cut.pins.iter().all(|&n| realizable(n))
                })
                .min_by_key(|c| (c.estimate.cells, c.estimate.depth, c.cut.table.len()))
                .map(|c| c.cut.as_ref());
            (cut, realizable(d))
        })?;
    let separate = sampled.is_none()
        || cells
            .iter()
            .all(|c| library.registers.separate(c, realizable));
    let plans = sampled
        .as_deref()
        .map(|roots| (roots, "-registered"))
        .into_iter()
        .chain(separate.then_some((cells.as_slice(), "")));
    for (roots, suffix) in plans.clone() {
        let mut previous = Vec::new();
        for &pref in &preferences {
            if covers.len() == MAX_COVERS {
                break;
            }
            let picks = search.select(roots, &library, pref)?;
            if previous.contains(&picks) {
                continue;
            }
            let Some(left) = after_cover(roots, &picks, remaining) else {
                continue;
            };
            remaining = left;
            covers.push((
                format!("{}{suffix}", pref.label()),
                search.materialize(roots, &picks),
            ));
            previous.push(picks);
        }
    }
    if covers.is_empty() {
        return Err(format!(
            "logic covers exceed {ROW_BUDGET} physical table rows"
        ));
    }
    remaining = pin_variants(&mut covers, remaining);
    // A programmable table can make most small subexpressions look cheap,
    // evicting the only useful boundary *before* supply is checked. Rebuild
    // the frontier without padding or transposition, only when mixed modes
    // exist and after retaining all ordinary placements and pin variants.
    let smallest = library.supply.keys().find_map(|m| match m {
        Mode::Table(rows) => Some(*rows),
        _ => None,
    });
    let Some(size) = smallest.filter(|_| !library.fixed.is_empty()) else {
        return Ok(covers);
    };
    for frontier in [
        Frontier::Exact,
        Frontier::Reserved,
        Frontier::Direct,
        Frontier::Feedback,
    ] {
        search.frontier = frontier;
        if covers.len() == MAX_COVERS || search.rows == 0 {
            break;
        }
        if frontier == Frontier::Reserved && !library.fixed_sizes.iter().any(|&n| n < size) {
            continue;
        }
        if frontier == Frontier::Feedback
            && !device.sites.iter().any(|s| s.kind.contains("_ce_high"))
        {
            continue;
        }
        let mut consumers = (frontier != Frontier::Exact).then(|| {
            let mut requested = vec![false; gates.len()];
            for net in cells.iter().flat_map(|c| c.inputs.values()) {
                requested[*net] = true;
            }
            requested
        });
        // The enable of q' = q XOR e may be internal until a physical
        // output register is selected. Also try keeping that boundary as
        // a consumer, *after* the original direct and reserved covers.
        if frontier == Frontier::Feedback {
            let requested = consumers.as_mut().unwrap();
            let outputs = cells
                .iter()
                .filter(|c| c.kind == "output")
                .map(|c| c.inputs["I"])
                .collect::<BTreeSet<_>>();
            let mut changed = false;
            for cell in &cells {
                if !cell.kind.starts_with("adff_high_") || cell.inputs.contains_key("EN") {
                    continue;
                }
                let Some(cut) = &gates[cell.inputs["D"]] else {
                    continue;
                };
                let q = cell.outputs["Q"];
                if outputs.contains(&q) && cut.table == [0, 1, 1, 0] && cut.pins.contains(&q) {
                    for &input in &cut.pins {
                        changed |= !requested[input];
                        requested[input] = true;
                    }
                }
            }
            if !changed {
                continue;
            }
        }
        search = search.enumerate(
            &gates,
            &library,
            consumers.as_deref().map(|data| (data, size)),
        );
        for (roots, suffix) in plans.clone() {
            for pref in [Preference::Target(4), Preference::Fixed] {
                if covers.len() == MAX_COVERS {
                    break;
                }
                let Ok(picks) = search.select(roots, &library, pref) else {
                    continue;
                };
                let Some(left) = after_cover(roots, &picks, remaining) else {
                    continue;
                };
                remaining = left;
                let candidate = search.materialize(roots, &picks);
                if !covers.iter().any(|(_, prior)| *prior == candidate) {
                    let strategy = match frontier {
                        Frontier::Reserved => "exact-reserved",
                        Frontier::Direct => "exact-direct",
                        Frontier::Feedback => "exact-feedback",
                        _ => "exact",
                    };
                    covers.push((format!("{strategy}-{}{suffix}", pref.label()), candidate));
                }
            }
        }
    }
    Ok(covers)
}

// Keep direct covers first. A physical input permutation is a simultaneous
// permutation of wires and truth addresses, including unused high pins.
fn pin_variants(covers: &mut Vec<(String, Circuit)>, mut remaining: usize) -> usize {
    let direct = covers.len();
    for i in 0..direct {
        let (label, circuit) = &covers[i];
        let mut swaps = Vec::new();
        for (index, cell) in circuit.cells.iter().enumerate() {
            if (cell.kind == "lut" || SAMPLED.contains(&cell.kind.as_str()))
                && cell.inputs.contains_key("I0")
                && cell.params.len() >= 4
            {
                swaps.push((index, cell.params.len().ilog2() as usize - 1));
            }
        }
        if swaps.is_empty() || covers.len() == MAX_COVERS {
            continue;
        }
        let Some(left) = circuit
            .cells
            .iter()
            .try_fold(remaining, |left, cell| left.checked_sub(cell.params.len()))
        else {
            continue;
        };
        remaining = left;
        let mut permuted = circuit.clone();
        for (index, high) in swaps {
            let cell = &mut permuted.cells[index];
            let first = cell.inputs.remove("I0").unwrap();
            if let Some(last) = cell.inputs.insert(format!("I{high}"), first) {
                cell.inputs.insert("I0".into(), last);
            }
            let mask = 1 << high;
            for low in (1..cell.params.len()).step_by(2) {
                if low & mask == 0 {
                    cell.params.swap(low, (low - 1) | mask);
                }
            }
        }
        covers.push((format!("{label}-swap"), permuted));
    }
    remaining
}
