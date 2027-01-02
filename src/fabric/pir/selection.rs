//! Keep speculative occupancy private. Only the validated winner is encoded.
mod channels;
mod fracture;
mod output_shadow;
mod pins;
mod reachable;
mod word_match;
use super::{Algorithm, Checks, Delivery, Fabric, Mapping, Negotiated, Solver, Synthesis};
use crate::fabric::{
    joint, pnr,
    profile::{self, Candidate, Profile, Targets},
    synth, timing, Circuit, Device, Layout, PinMap,
};
use num_rational::BigRational;
use num_traits::Zero;
use serde_json::{json, Value};
use std::collections::{btree_map::Entry, BTreeMap, BTreeSet};

// Propose a spatial copy of a purely combinational driver. Do not duplicate
// state, ports, hard macros or synchronizers. Keep the original cover too.
pub(super) fn replicate(circuit: &Circuit) -> Option<Circuit> {
    let fresh = circuit
        .cells
        .iter()
        .flat_map(|cell| cell.outputs.values())
        .max()
        .copied()?
        .checked_add(1)?;
    let mut fanout = vec![0usize; fresh];
    for &net in circuit.cells.iter().flat_map(|cell| cell.inputs.values()) {
        fanout[net] += 1;
    }
    let driver = circuit
        .cells
        .iter()
        .filter(|cell| cell.kind == "lut" && !cell.inputs.is_empty())
        .max_by_key(|cell| fanout[cell.outputs["O"]])?;
    let net = driver.outputs["O"];
    if fanout[net] < 2 {
        return None;
    }
    let mut copy = driver.clone();
    copy.name.push_str("$copy");
    copy.outputs.insert("O".into(), fresh);
    let mut variant = circuit.clone();
    for pin in variant
        .cells
        .iter_mut()
        .flat_map(|cell| cell.inputs.values_mut())
        .filter(|v| **v == net)
        .skip(fanout[net] / 2)
    {
        *pin = fresh;
    }
    variant.cells.push(copy);
    Some(variant)
}

// Only the selected layout survives selection. Never retain a full
// configuration image or an expanded timing report per trial.
struct Choice {
    cover: usize,
    layout: Layout,
    router: Option<Value>,
}

fn counts(device: &Device, rules: Option<&joint::Decisions<'_>>) -> BTreeMap<String, u64> {
    if let Some(pools) = rules.map(joint::Decisions::pools).filter(|p| !p.is_empty()) {
        return pools.clone();
    }
    let supply = device
        .sites
        .iter()
        .filter(|s| s.pad.is_none())
        .flat_map(|s| s.resources.iter())
        .collect::<BTreeSet<_>>();
    BTreeMap::from([("core".to_owned(), supply.len() as u64)])
}

fn key(
    name: &str,
    device: &Device,
    rules: Option<&joint::Decisions<'_>>,
    layout: &Layout,
) -> String {
    let sites = layout
        .sites
        .iter()
        .map(|&i| device.sites[i].name.as_str())
        .collect::<Vec<_>>();
    let mut routes = Vec::new();
    for (&net, hops) in &layout.routes {
        let path = if let Some(rules) = rules {
            let mut names = hops
                .iter()
                .map(|&hop| rules.switch_name(hop))
                .collect::<Vec<_>>();
            names.sort_unstable();
            json!(names)
        } else {
            let mut path = hops.clone();
            path.sort_unstable();
            json!(path)
        };
        routes.push((net, path));
    }
    json!([name, sites, routes]).to_string()
}

fn propose(
    problem: &Mapping<'_>,
    rules: Option<&joint::Decisions<'_>>,
    seed: u64,
    solver: Option<Algorithm>,
    work: &mut joint::Trials,
) -> Result<(joint::SearchReport, Option<Value>), String> {
    let (layout, stats) = match (solver, rules) {
        (None, Some(rules)) => {
            let search = rules.solve_indexed(
                problem.circuit,
                problem.pins,
                seed,
                &problem.fabric.incoming,
                work,
            )?;
            return Ok((search, None));
        }
        (Some(Algorithm::Branch { threads }), _) => {
            let (layout, stats) =
                pnr::BranchRouter { threads }.propose_with_stats(problem, seed)?;
            (layout, Some(json!(stats)))
        }
        _ => (Negotiated.propose(problem, seed)?, None),
    };
    Ok((
        joint::SearchReport {
            layouts: vec![layout],
            ..Default::default()
        },
        stats,
    ))
}

fn legacy_pool_peak(occupied: &BTreeMap<String, u64>, targets: &Targets) -> BigRational {
    occupied
        .iter()
        .filter(|(name, _)| targets.available[*name] != 0)
        .map(|(name, &n)| BigRational::new(n.into(), targets.available[name].into()))
        .max()
        .unwrap_or_else(BigRational::zero)
}

/// Full ordered inputs to physical search, including failed alternatives.
/// Replicas are derived deterministically from these direct covers.
#[derive(PartialEq, Eq)]
pub(super) struct Covers {
    pub direct: Vec<(String, Circuit)>,
    original: usize,
    shared: usize,
    pub conflicts: Vec<String>,
}

impl Covers {
    pub(super) fn include_reachable(&mut self, fabric: &Fabric<'_>, pins: &PinMap) {
        self.shared = reachable::extend(&mut self.direct, fabric, pins);
    }
}

#[cfg(test)]
thread_local! {
    pub(super) static PASSES: std::cell::Cell<usize> = const { std::cell::Cell::new(0) };
}

pub(super) fn alternatives(
    view: &Synthesis<'_>,
    fabric: &Fabric<'_>,
    pins: &PinMap,
    timing_bindings: Option<&Value>,
) -> Result<Covers, String> {
    #[cfg(test)]
    PASSES.set(PASSES.get() + 1);
    let mut conflicts = Vec::new();
    let ordinary = synth::alternatives(view.design, fabric.device);
    let mut covers = word_match::extend(ordinary, view.design, fabric, pins)?;
    fracture::extend(&mut covers, fabric.device, pins, &mut conflicts);
    if let Some(bindings) = timing_bindings {
        pins::extend(&mut covers, bindings);
    }
    output_shadow::extend(&mut covers, view.design, fabric, pins);
    let mut result = Covers {
        original: covers.len(),
        shared: covers.len(),
        direct: covers,
        conflicts,
    };
    if timing_bindings.is_some() {
        result.include_reachable(fabric, pins);
    }
    Ok(result)
}

pub(super) fn choose(
    view: &Synthesis<'_>,
    fabric: &Fabric<'_>,
    bindings: &Value,
    pins: &PinMap,
    seed: u64,
    profile: Option<Profile>,
    solver: Option<Algorithm>,
) -> Result<Delivery, String> {
    let checks = Checks::new(fabric, bindings)?;
    let candidates = alternatives(view, fabric, pins, profile.map(|_| bindings))?;
    search(
        view,
        fabric,
        &checks,
        pins,
        (seed, solver),
        profile,
        candidates,
    )
}

pub(super) fn search(
    view: &Synthesis<'_>,
    fabric: &Fabric<'_>,
    checks: &Checks<'_>,
    pins: &PinMap,
    (seed, solver): (u64, Option<Algorithm>),
    profile: Option<Profile>,
    candidates: Covers,
) -> Result<Delivery, String> {
    let device = fabric.device;
    let Covers {
        direct: mut covers,
        original,
        mut shared,
        mut conflicts,
    } = candidates;
    let initial_conflicts = conflicts.len();
    let rules = checks.rules.as_ref();
    let mut targets = Targets::default();
    let channels = if profile.is_some() {
        targets.available = counts(device, rules);
        channels::Channels::read(device, checks.bindings)?
    } else {
        None
    };
    let mut scores = Vec::new();
    let mut required = Vec::new();
    let mut choices = Vec::new();
    let mut search_conflicts = Vec::new();
    let mut measurements = BTreeMap::new();
    let mut exhaustive = true;
    let mut work = joint::Trials::default();
    if let (Some(policy), None, Some(rules)) = (profile, solver, rules) {
        work.prioritize(
            rules,
            &fabric.incoming,
            policy,
            checks.prepared()?,
            view.timing,
        );
    }

    // Generate copies lazily, including as recovery when no shared cover fits.
    let mut direct = covers.len();
    // Try every prior unranked proposal before paying for another graph
    // walk. Ranked searches require the full set before comparing a cache.
    let proposals = |range: std::ops::Range<usize>| {
        range
            .clone()
            .map(|i| (i, false))
            .chain(range.map(|i| (i, true)))
    };
    // Keep existing fanout replicas ahead of the new split-constant covers.
    let batches = |start, boundary, end| proposals(start..boundary).chain(proposals(boundary..end));
    let mut queue = batches(0, original, original);
    let mut expanded = false;
    loop {
        let Some((cover, copy)) = queue.next() else {
            if expanded {
                break;
            }
            expanded = true;
            if profile.is_none() {
                covers.truncate(direct);
                shared = reachable::extend(&mut covers, fabric, pins);
                direct = covers.len();
            }
            queue = batches(original, shared, direct);
            continue;
        };
        let id = if copy {
            let (name, circuit) = &covers[cover];
            let Some(replica) = replicate(circuit) else {
                continue;
            };
            covers.push((format!("{name}-replicated"), replica));
            covers.len() - 1
        } else {
            cover
        };
        let (name, circuit) = &covers[id];
        let problem = || Mapping {
            fabric,
            circuit,
            pins,
        };
        let (found, router) = match propose(&problem(), rules, seed, solver, &mut work) {
            Ok(found) => found,
            Err(e) => {
                conflicts.push(format!("{name}: {e}"));
                exhaustive = false;
                continue;
            }
        };
        exhaustive &= found.exhaustive;
        // An empty *complete* search rules out this cover. It does not
        // make a fully enumerated sibling layout heuristic.
        if found.layouts.is_empty() {
            conflicts.push(format!("{name}: {}", found.empty_reason()));
            continue;
        }
        if profile.is_some() {
            for reason in found
                .conflicts
                .into_iter()
                .take(32 - search_conflicts.len())
            {
                search_conflicts.push(json!({"mapping":name, "reason":reason}));
            }
        }
        for layout in found.layouts {
            let (checked, analysis, mut occupied) =
                match checks.check(problem(), layout, view.timing) {
                    Ok(result) => result,
                    Err(e) => {
                        if conflicts.len() < 32 {
                            conflicts.push(format!("{name}: {e}"));
                        }
                        continue;
                    }
                };
            if profile.is_none() {
                let transfer = checked.transmit(None)?;
                let layout = checked.physical.layout;
                let (mapping, circuit) = covers.swap_remove(id);
                return Ok(Delivery {
                    circuit,
                    layout,
                    analysis,
                    image: transfer.image,
                    frames: transfer.frames,
                    transfer: transfer.report,
                    mapping,
                    optimization: Value::Null,
                    ranked: None,
                    router,
                });
            }
            let key = key(name, device, rules, checked.layout());
            work.first_checked.get_or_insert_with(|| key.clone());
            let Entry::Vacant(record) = measurements.entry(key.clone()) else {
                continue;
            };
            let objectives = timing::objectives(&analysis)?;
            for (endpoint, scale) in &objectives.required {
                if let Some(earlier) = targets.reference_ps.insert(endpoint.clone(), scale.clone())
                {
                    if &earlier != scale {
                        return Err(format!("inconsistent timing budget at {endpoint}"));
                    }
                }
            }
            required.push(objectives.required);
            // The board can select an additional reference not driven by
            // the user circuit. Account for the verified union, not the sum
            // of two independently charged trees.
            let network = &analysis["scenarios"]["network"];
            if let Some(total) = network["occupied"].as_object().filter(|m| !m.is_empty()) {
                for (pool, count) in total {
                    occupied.insert(pool.clone(), count.as_u64().expect("verified pool count"));
                }
            }
            let (peak, local) = match &channels {
                Some(channels) => {
                    let roots: Vec<_> = network["backup_roots"]
                        .as_array()
                        .into_iter()
                        .flatten()
                        .map(|wire| wire.as_u64().expect("verified reference wire") as u32)
                        .collect();
                    channels.measure(&checked, &roots)
                }
                None => (legacy_pool_peak(&occupied, &targets), Value::Null),
            };
            record.insert(local);
            scores.push(Candidate {
                key,
                occupied,
                slack_ps: objectives.slacks,
                rejected: objectives.missing,
                peak,
            });
            choices.push(Choice {
                cover: id,
                router: router.clone(),
                layout: checked.physical.layout,
            });
        }
    }
    if scores.is_empty() {
        if let Some(rules) = rules {
            conflicts.extend(rules.branch_witnesses(&fabric.incoming, &covers, pins));
        }
        return Err(format!(
            "no verified implementation: {}",
            conflicts.join("; ")
        ));
    }
    let mut result = profile::select_mapped(
        profile.expect("ranking requested"),
        &targets,
        &scores,
        &required,
    )?;
    if channels.is_some() {
        result.report["peak_basis"] = json!("local_channels");
        for row in result.report["candidates"]
            .as_array_mut()
            .expect("ranked candidates")
        {
            let key = row["key"].as_str().expect("physical key");
            row["channels"] = measurements.remove(key).expect("checked local usage");
        }
    } else {
        result.report["peak_basis"] = json!("legacy_pool");
    }
    result.report["mapping_failures"] = json!(conflicts);
    result.report["search_conflicts"] = Value::Array(search_conflicts);
    result.report["layouts_exhaustive"] = json!(exhaustive);
    if solver.is_none() && rules.is_some() && !work.sampled {
        result.report["search_trials"] = json!(work);
    }
    if work.mode_attempts != 0 {
        result.report["sampled_trials"] = json!({
            "route_calls": work.route_attempts,
            "same_terminal_proposals": work.mode_attempts,
            "first_checked": work.first_checked,
        });
    }
    let Some(winner) = result.winner else {
        return Err(format!("no eligible candidate: {}", result.report));
    };
    let Choice {
        cover,
        layout,
        router,
    } = choices.swap_remove(winner);
    let (mapping, circuit) = if fabric.resident && cover < direct {
        covers[cover].clone()
    } else {
        covers.swap_remove(cover)
    };
    let ranked = fabric.resident.then(|| {
        covers.truncate(direct);
        conflicts.truncate(initial_conflicts);
        Covers {
            direct: covers,
            original,
            shared,
            conflicts,
        }
    });
    let (checked, analysis, _) = checks.check(
        Mapping {
            fabric,
            circuit: &circuit,
            pins,
        },
        layout,
        view.timing,
    )?;
    let transfer = checked.transmit(None)?;
    let layout = checked.physical.layout;
    Ok(Delivery {
        circuit,
        layout,
        analysis,
        image: transfer.image,
        frames: transfer.frames,
        transfer: transfer.report,
        mapping,
        optimization: result.report,
        ranked,
        router,
    })
}
