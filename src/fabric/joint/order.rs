//! Prioritize comparable parallel arcs, without changing their identity,
//! feasibility, traversal budget or the order of other choices.
use super::{search::MAX_GRAPH, Decisions, Trials, Wire};
use crate::fabric::{
    pnr::Incoming,
    profile::{pressure, Profile},
    timing::Prepared,
};
use crate::timing::TimingIr;
use num_bigint::BigInt;
use num_rational::BigRational;
use std::collections::BTreeMap;

pub(super) type Order = BTreeMap<Wire, Vec<(Wire, u32)>>;

impl Trials {
    pub(in crate::fabric) fn prioritize(
        &mut self,
        decisions: &Decisions<'_>,
        index: &Incoming<'_>,
        profile: Profile,
        timing: &Prepared<'_>,
        constraints: &TimingIr,
    ) {
        let graph = decisions.graph;
        if graph.edges.len() + index.len() > MAX_GRAPH || decisions.device.bits > 1 << 20 {
            return;
        }
        let Some(period) = constraints
            .clocks
            .values()
            .map(|clock| clock.waveform.period.seconds())
            .min()
        else {
            return;
        };
        let period_ps = period * BigInt::from(1_000_000_000_000u64);
        let rules = &decisions.rules;
        let count = rules.pools.values().filter(|&&n| n != 0).count();
        let mut maxima = None;
        for to in 0..graph.edges.len() as Wire {
            // Incoming rows are already grouped by source. Only materialize
            // a second order if there are actual parallel alternatives.
            let row = index.at(to);
            if !row.windows(2).any(|pair| pair[0].0 == pair[1].0) {
                continue;
            }
            let delays = maxima.get_or_insert_with(|| timing.switch_maxima());
            let mut sorted: Vec<_> = row.iter().rev().copied().collect();
            for group in sorted.chunk_by_mut(|a, b| a.0 == b.0) {
                if group.len() < 2 {
                    continue;
                }
                for inverted in [false, true] {
                    let mut options = Vec::new();
                    let mut positions = Vec::new();
                    for (pos, &(from, ordinal)) in group.iter().enumerate() {
                        let edge = ordinal as usize;
                        if graph.edges[from as usize][edge].invert != inverted {
                            continue;
                        }
                        let request = &rules.switches[&(from, edge)];
                        let Some(&delay) = delays.get(request.name.as_str()) else {
                            continue;
                        };
                        // Claims on closed pools are rejected by search. Never
                        // divide by their capacity while estimating an order.
                        if request.claims.keys().any(|k| rules.pools[k] == 0) {
                            continue;
                        }
                        let claims = request
                            .claims
                            .iter()
                            .map(|(name, &n)| (name.as_str(), n, rules.pools[name]));
                        let (area, _) = pressure(claims, count);
                        let time = BigRational::from_integer(delay.into()) / &period_ps;
                        let score = profile.score(&area, Some(&time));
                        positions.push(pos);
                        options.push((score, ordinal));
                    }
                    options.sort_unstable();
                    for (pos, (_, ordinal)) in positions.into_iter().zip(options) {
                        group[pos].1 = ordinal;
                    }
                }
            }
            if !sorted.iter().eq(row.iter().rev()) {
                self.order.insert(to, sorted);
            }
        }
        self.reordered_rows = self.order.len();
    }
}
