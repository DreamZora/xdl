//! Prioritize comparable switches and sites without changing identity,
//! feasibility or the order of unrelated choices.
use super::{claims::Demand, search::MAX_GRAPH, Decisions, Trials, Wire};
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

pub(super) struct SiteOrder {
    pub at_position: usize,
    pub preferred: [usize; 2],
}

struct Costs<'a> {
    profile: Profile,
    period_ps: BigRational,
    pools: &'a BTreeMap<String, u64>,
    count: usize,
}

impl Costs<'_> {
    fn score(&self, request: &Demand, delay: u32) -> Option<Vec<BigRational>> {
        // Closed pools are rejected by search, never divide by their capacity.
        if request.claims.keys().any(|k| self.pools[k] == 0) {
            return None;
        }
        let claims = request
            .claims
            .iter()
            .map(|(name, &n)| (name.as_str(), n, self.pools[name]));
        let (area, _) = pressure(claims, self.count);
        let time = BigRational::from_integer(delay.into()) / &self.period_ps;
        Some(self.profile.score(&area, Some(&time)))
    }
}

impl Trials {
    fn order_sites(&mut self, decisions: &Decisions<'_>, costs: &Costs<'_>, timing: &Prepared<'_>) {
        let delays = timing.site_maxima();
        let mut groups = BTreeMap::<_, Vec<usize>>::new();
        for (id, site) in decisions.device.sites.iter().enumerate() {
            if site.pad.is_none() && delays.get(id).is_some_and(Option::is_some) {
                groups
                    .entry((&site.kind, site.params.len(), &site.pins))
                    .or_default()
                    .push(id);
            }
        }
        for ids in groups.values().filter(|group| group.len() > 1) {
            let mut choices = Vec::new();
            for &id in ids {
                let Some(score) = costs.score(&decisions.rules.sites[id], delays[id].unwrap())
                else {
                    continue;
                };
                choices.push((score, id));
            }
            if choices.len() < 2 || choices.len() != ids.len() {
                continue;
            }
            choices.sort_unstable();
            let preferred = [choices[0].1, choices[1].1];
            for (&id, (_, at_position)) in ids.iter().zip(choices) {
                self.sites.insert(
                    id,
                    SiteOrder {
                        at_position,
                        preferred,
                    },
                );
            }
        }
    }

    pub(in crate::fabric) fn prioritize(
        &mut self,
        decisions: &Decisions<'_>,
        index: &Incoming<'_>,
        profile: Profile,
        timing: &Prepared<'_>,
        constraints: &TimingIr,
    ) {
        let graph = decisions.graph;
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
        let costs = Costs {
            profile,
            period_ps,
            pools: &rules.pools,
            count,
        };
        self.order_sites(decisions, &costs, timing);
        if graph.edges.len() + index.len() > MAX_GRAPH || decisions.device.bits > super::SAMPLE_BITS
        {
            return;
        }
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
                        let Some(score) = costs.score(request, delay) else {
                            continue;
                        };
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
