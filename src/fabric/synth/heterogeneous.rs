//! Schema 2: enumerate cuts once, then cover the live cones with actual
//! table sizes and fixed functions. Counts guide selection; shared resources,
//! reachability and configuration conflicts are checked on the physical graph.
use super::lut::{repack, Cut, Network};
use super::{Cell, Circuit, Device, Net};
use std::collections::{BTreeMap, HashMap};
use std::rc::Rc;

// Search and storage budgets, not bounds on device or design arity.
const CUTS_PER_NET: usize = 12;
const MAX_COVERS: usize = 16;
const ROW_BUDGET: usize = 1 << 25;

#[derive(Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
enum Mode<'d> {
    Fixed(&'d str),
    Table(usize), // physical rows, including unused address pins
}

impl Mode<'_> {
    fn rows(self) -> usize {
        match self {
            Self::Fixed(_) => 0,
            Self::Table(rows) => rows,
        }
    }
}

#[derive(Default)]
struct Library<'d> {
    supply: BTreeMap<Mode<'d>, usize>,
    fixed: HashMap<Vec<u8>, &'d str>,
    arity: usize,
}

impl<'d> Library<'d> {
    fn read(device: &'d Device) -> Result<Self, String> {
        let mut library = Self::default();
        for site in &device.sites {
            let (mode, rows) = if site.kind == "lut" {
                let rows = site.params.len();
                (Mode::Table(rows), rows)
            } else if let Some(bits) = site.kind.strip_prefix("truth:") {
                if !site.params.is_empty() || !bits.bytes().all(|b| matches!(b, b'0' | b'1')) {
                    return Err(format!("{}: invalid fixed truth", site.name));
                }
                let name = site.kind.as_str();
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

    fn modes(&self, cut: &Cut) -> impl Iterator<Item = Mode<'d>> + '_ {
        self.fixed
            .get(&cut.table)
            .copied()
            .map(Mode::Fixed)
            .into_iter()
            .chain(
                self.supply
                    .range(Mode::Table(cut.table.len())..)
                    .map(|(&mode, _)| mode),
            )
    }
}

// Tree estimates do not count sharing; each final cover visits a net only once.
#[derive(Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
struct Estimate {
    blocked: bool,
    cells: usize,
    depth: usize,
}

struct Choice {
    cut: Rc<Cut>,
    estimate: Estimate,
}

struct Search {
    rows: usize,
    truncated: bool,
    choices: Vec<Vec<Choice>>,
}

impl Search {
    fn grow(gates: Vec<Option<Rc<Cut>>>, library: &Library<'_>) -> Self {
        let mut search = Self {
            choices: Vec::with_capacity(gates.len()),
            rows: ROW_BUDGET,
            truncated: false,
        };
        for gate in gates {
            let options = match gate {
                None => Vec::new(),
                Some(gate) => search.expand(gate, library),
            };
            search.choices.push(options);
        }
        search
    }

    fn expand(&mut self, gate: Rc<Cut>, library: &Library<'_>) -> Vec<Choice> {
        let mut cuts = vec![Rc::clone(&gate)];
        // For each direct child, either stop at that wire or cross one of
        // its cuts. Intermediate equations need not have a matching site:
        // a fixed NAND can absorb an AND that is not available separately.
        for &input in gate.pins.iter().rev() {
            for i in 0..cuts.len() {
                if !cuts[i].pins.contains(&input) {
                    continue;
                }
                for child in &self.choices[input] {
                    let merged = cuts[i].through(input, &child.cut, library.arity, |rows| {
                        if rows > self.rows {
                            self.truncated = true;
                            return false;
                        }
                        self.rows -= rows;
                        true
                    });
                    if let Some(cut) = merged {
                        if !cuts.iter().any(|old| **old == cut) {
                            cuts.push(Rc::new(cut));
                        }
                    }
                }
            }
        }
        let mut options: Vec<_> = cuts
            .into_iter()
            .map(|cut| {
                let mut estimate = Estimate {
                    blocked: library.modes(&cut).next().is_none(),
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
                Choice { cut, estimate }
            })
            .collect();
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
    Target(usize),
}

impl Preference {
    fn label(self) -> String {
        match self {
            Self::Compact => "compact".into(),
            Self::Shallow => "shallow".into(),
            Self::Target(rows) => format!("cut-{}", rows.ilog2()),
        }
    }

    fn rank(self, choice: &Choice, rows: usize) -> (bool, usize, usize, usize) {
        let Estimate { cells, depth, .. } = choice.estimate;
        match self {
            Self::Compact => (false, cells, depth, rows),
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

impl Search {
    fn select<'d>(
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
                for mode in library.modes(&option.cut) {
                    let key = (
                        supply[&mode] == 0,
                        pref.rank(option, mode.rows()),
                        index,
                        mode,
                    );
                    best = Some(best.map_or(key, |old| key.min(old)));
                }
            }
            let Some((_, _, index, mode)) = best else {
                let reason = if self.truncated {
                    "cut search budget reached"
                } else {
                    "no matching table or fixed truth"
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

    fn materialize(&self, cells: &[Cell], picks: &[Pick<'_>]) -> Circuit {
        let mut result = cells.to_vec();
        for pick in picks {
            let cut = &self.choices[pick.net][pick.index].cut;
            let cell = match pick.mode {
                Mode::Fixed(name) => cut.cell(pick.net, name, Vec::new()),
                Mode::Table(rows) => {
                    cut.cell(pick.net, "lut", cut.table.repeat(rows / cut.table.len()))
                }
            };
            result.push(cell);
        }
        repack(result, self.choices.len())
    }
}

pub(super) fn covers(logic: Network, device: &Device) -> Result<Vec<(String, Circuit)>, String> {
    let library = Library::read(device)?;
    let (cells, gates) = logic.live();
    let search = Search::grow(gates, &library);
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
    let mut covers = Vec::new();
    let mut previous = Vec::new();
    let mut remaining: usize = ROW_BUDGET;
    for pref in preferences {
        let picks = search.select(&cells, &library, pref)?;
        if previous.contains(&picks) {
            continue;
        }
        // Check the padded physical rows before allocating or copying.
        let Some(left) = picks
            .iter()
            .try_fold(remaining, |rows, p| rows.checked_sub(p.mode.rows()))
        else {
            continue;
        };
        remaining = left;
        covers.push((pref.label(), search.materialize(&cells, &picks)));
        previous.push(picks);
        if covers.len() == MAX_COVERS {
            break;
        }
    }
    if covers.is_empty() {
        return Err(format!(
            "logic covers exceed {ROW_BUDGET} physical table rows"
        ));
    }
    super::registered::variants(&mut covers, device, &mut remaining, MAX_COVERS);
    pin_variants(&mut covers, remaining);
    Ok(covers)
}

// Keep direct covers first. A physical input permutation is a simultaneous
// permutation of wires and truth addresses, including unused high pins.
fn pin_variants(covers: &mut Vec<(String, Circuit)>, mut remaining: usize) {
    let direct = covers.len();
    for i in 0..direct {
        let (label, circuit) = &covers[i];
        let mut swaps = Vec::new();
        for (index, cell) in circuit.cells.iter().enumerate() {
            if matches!(cell.kind.as_str(), "lut" | "registered_table")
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
}
