//! Keep speculative occupancy private. Only the validated winner is encoded.
mod fracture;
use super::{check_layout, Algorithm, Delivery, Fabric, Mapping, Negotiated, Solver, Synthesis};
use crate::fabric::{
    joint, pnr,
    profile::{self, Candidate, Profile, Targets},
    synth, timing, Circuit, Device, Layout, PinMap, Wire,
};
use num_rational::BigRational;
use num_traits::Zero;
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};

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

// Only the selected layout and its cover need survive selection. Never retain
// a full configuration image or an expanded timing report per trial.
struct Choice {
    cover: usize,
    layout: Layout,
    router: Option<Value>,
}

fn counts(device: &Device, bindings: &Value) -> BTreeMap<String, u64> {
    if let Some(pools) = bindings["pools"].as_object().filter(|p| !p.is_empty()) {
        return pools
            .iter()
            .map(|(name, value)| (name.clone(), value.as_u64().expect("validated capacity")))
            .collect();
    }
    let supply = device
        .sites
        .iter()
        .filter(|s| s.pad.is_none())
        .flat_map(|s| s.resources.iter())
        .collect::<BTreeSet<_>>();
    BTreeMap::from([("core".to_owned(), supply.len() as u64)])
}

// Resolve each named edge once per request, outside the ranking loop. Two
// switches joining the same wires may implement different configurations.
type Names<'a> = BTreeMap<(Wire, usize), &'a str>;

fn switch_names(bindings: &Value) -> Names<'_> {
    bindings["switches"]
        .as_array()
        .into_iter()
        .flatten()
        .map(|s| {
            let hop = (
                s["from"].as_u64().unwrap() as Wire,
                s["index"].as_u64().unwrap() as usize,
            );
            (hop, s["name"].as_str().unwrap())
        })
        .collect()
}

fn key(name: &str, device: &Device, switches: &Names<'_>, layout: &Layout) -> String {
    let sites = layout
        .sites
        .iter()
        .map(|&i| device.sites[i].name.as_str())
        .collect::<Vec<_>>();
    let mut routes = Vec::new();
    for (&net, hops) in &layout.routes {
        let path = if switches.is_empty() {
            let mut path = hops.clone();
            path.sort_unstable();
            json!(path)
        } else {
            let mut path = hops.iter().map(|edge| switches[edge]).collect::<Vec<_>>();
            path.sort_unstable();
            json!(path)
        };
        routes.push((net, path));
    }
    json!([name, sites, routes]).to_string()
}

fn propose(
    problem: &Mapping<'_>,
    bindings: &Value,
    seed: u64,
    solver: Option<Algorithm>,
) -> Result<(joint::SearchReport, Option<Value>), String> {
    let fabric = problem.fabric;
    let (layout, stats) = match solver {
        None if !bindings.is_null() => {
            let search = joint::solve_indexed(
                problem.circuit,
                fabric.device,
                fabric.graph,
                problem.pins,
                bindings,
                seed,
                &fabric.incoming,
            )?;
            return Ok((search, None));
        }
        Some(Algorithm::Branch { threads }) => {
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

fn peak(occupied: &BTreeMap<String, u64>, targets: &Targets) -> BigRational {
    occupied
        .iter()
        .filter(|(name, _)| targets.available[*name] != 0)
        .map(|(name, &n)| BigRational::new(n.into(), targets.available[name].into()))
        .max()
        .unwrap_or_else(BigRational::zero)
}

pub(super) fn alternatives(
    view: &Synthesis<'_>,
    fabric: &Fabric<'_>,
    pins: &PinMap,
    conflicts: &mut Vec<String>,
) -> Result<Vec<(String, Circuit)>, String> {
    let mut covers = synth::alternatives(view.design, fabric.device)?;
    fracture::extend(&mut covers, fabric.device, pins, conflicts);
    Ok(covers)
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
    let device = fabric.device;
    let mut conflicts = Vec::new();
    let mut covers = alternatives(view, fabric, pins, &mut conflicts)?;
    let names = profile.map(|_| switch_names(bindings)).unwrap_or_default();
    let mut targets = Targets::default();
    if profile.is_some() {
        targets.available = counts(device, bindings);
    }
    let mut scores = Vec::new();
    let mut required = Vec::new();
    let mut choices = Vec::new();
    let mut search_conflicts = Vec::new();
    let mut seen = BTreeSet::new();
    let mut exhaustive = true;

    // Generate copies lazily, including as recovery when no shared cover fits.
    let direct = covers.len();
    for cover in 0..direct * 2 {
        if cover >= direct {
            let (name, circuit) = &covers[cover - direct];
            let Some(replica) = replicate(circuit) else {
                continue;
            };
            covers.push((format!("{name}-replicated"), replica));
        }
        let id = if cover < direct {
            cover
        } else {
            covers.len() - 1
        };
        let (name, circuit) = &covers[id];
        let problem = || Mapping {
            fabric,
            circuit,
            pins,
        };
        let (found, router) = match propose(&problem(), bindings, seed, solver) {
            Ok(found) => found,
            Err(e) => {
                conflicts.push(format!("{name}: {e}"));
                exhaustive = false;
                continue;
            }
        };
        exhaustive &= found.exhaustive;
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
            let (checked, analysis, occupied) =
                match check_layout(problem(), layout, bindings, view.timing) {
                    Ok(result) => result,
                    Err(e) => {
                        if conflicts.len() < 32 {
                            conflicts.push(format!("{name}: {e}"));
                        }
                        continue;
                    }
                };
            if profile.is_none() {
                let image = checked.encode()?;
                let layout = checked.physical.layout;
                let (mapping, circuit) = covers.swap_remove(id);
                return Ok(Delivery {
                    circuit,
                    layout,
                    analysis,
                    image,
                    mapping,
                    optimization: Value::Null,
                    router,
                });
            }
            let key = key(name, device, &names, checked.layout());
            if !seen.insert(key.clone()) {
                continue;
            }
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
            let peak = peak(&occupied, &targets);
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
    let Some(winner) = result.winner else {
        return Err(format!("no eligible candidate: {}", result.report));
    };
    let Choice {
        cover,
        layout,
        router,
    } = choices.swap_remove(winner);
    let (mapping, circuit) = covers.swap_remove(cover);
    let (checked, analysis, _) = check_layout(
        Mapping {
            fabric,
            circuit: &circuit,
            pins,
        },
        layout,
        bindings,
        view.timing,
    )?;
    let image = checked.encode()?;
    let layout = checked.physical.layout;
    result.report["mapping_failures"] = json!(conflicts);
    result.report["search_conflicts"] = Value::Array(search_conflicts);
    result.report["layouts_exhaustive"] = json!(exhaustive);
    Ok(Delivery {
        circuit,
        layout,
        analysis,
        image,
        mapping,
        optimization: result.report,
        router,
    })
}
