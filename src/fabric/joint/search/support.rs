//! Remove a site only if some neighbor has no possible connection to it,
//! even allowing all switches, polarities and resource combinations.
//! Domains belong to the whole search, not the current placement prefix.
use super::{Frame, Problem, Search, Step, Wire};
use std::collections::HashMap;

type Pin<'a> = (usize, &'a str); // search rank, logical pin

struct Reach {
    seen: Vec<usize>,
    pass: usize,
    stack: Vec<Wire>,
    remaining: usize,
}

impl Reach {
    fn visit(&mut self, wire: Wire) {
        let seen = &mut self.seen[wire as usize];
        if *seen != self.pass {
            *seen = self.pass;
            self.stack.push(wire);
        }
    }

    // Propagate one end of a logical connection to all possible peers.
    // Stop before pruning on a partial walk; previous eliminations stand.
    fn constrain(
        &mut self,
        problem: &Problem<'_>,
        domains: &mut [Vec<usize>],
        (from, start): Pin<'_>,
        (to, end): Pin<'_>,
        reverse: bool,
    ) -> Option<bool> {
        self.remaining = self
            .remaining
            .checked_sub(1 + domains[from].len() + domains[to].len())?;
        self.pass += 1;
        let sites = &problem.device.sites;
        for &slot in &domains[from] {
            let &wire = sites[slot].pins.get(start)?;
            if wire as usize >= self.seen.len() {
                return None;
            }
            self.visit(wire);
        }
        while let Some(wire) = self.stack.pop() {
            if reverse {
                let row = problem.index.at(wire);
                self.remaining = self.remaining.checked_sub(row.len())?;
                for &(previous, _) in row {
                    self.visit(previous);
                }
            } else {
                let row = &problem.graph.edges[wire as usize];
                self.remaining = self.remaining.checked_sub(row.len())?;
                for edge in row {
                    self.visit(edge.to);
                }
            }
        }
        let before = domains[to].len();
        domains[to].retain(|&slot| {
            sites[slot]
                .pins
                .get(end)
                .and_then(|&w| self.seen.get(w as usize))
                == Some(&self.pass)
        });
        Some(domains[to].len() < before)
    }
}

pub(super) fn prune(search: &mut Search<'_>, stack: &mut Vec<Frame>) {
    let mut domains: Vec<_> = search
        .choices
        .iter()
        .map(|(_, sites)| sites.clone())
        .collect();
    let cells = &search.problem.circuit.cells;
    let mut drivers = HashMap::new();
    for (rank, &(id, _)) in search.choices.iter().enumerate() {
        for (pin, &net) in &cells[id].outputs {
            drivers.insert(net, (rank, pin.as_str()));
        }
    }
    let mut walk = Reach {
        seen: vec![0; search.island.len()],
        pass: 0,
        stack: Vec::new(),
        remaining: 1 << 20, // endpoint probes and traversed arcs per mapping
    };
    'round: loop {
        let mut changed = false;
        for (rank, &(id, _)) in search.choices.iter().enumerate() {
            for (pin, net) in &cells[id].inputs {
                let source = drivers[net];
                let sink = (rank, pin.as_str());
                for (a, b, reverse) in [(source, sink, false), (sink, source, true)] {
                    let Some(reduced) = walk.constrain(search.problem, &mut domains, a, b, reverse)
                    else {
                        break 'round;
                    };
                    changed |= reduced;
                    if domains[b.0].is_empty() {
                        // Leave contradictions to the original diagnostic search.
                        return;
                    }
                }
            }
        }
        if !changed {
            break;
        }
    }

    // Domain order is unchanged. Translate each live cursor past exactly
    // its surviving tried choices. If its active site disappeared, drop all
    // descendants; the next ordinary rollback undoes their claims together.
    for (rank, ((_, sites), kept)) in search.choices.iter_mut().zip(domains).enumerate() {
        if rank < stack.len() && sites.len() != kept.len() {
            let frame = &mut stack[rank];
            debug_assert!(matches!(frame.step, Step::Site(r) if r == rank));
            let mut next = 0;
            let mut active = false;
            for &slot in &sites[..frame.next] {
                active = kept.get(next) == Some(&slot);
                next += usize::from(active);
            }
            frame.next = next;
            if !active {
                stack.truncate(rank + 1);
            }
        }
        *sites = kept;
    }
}
