//! Keep speculative occupancy private. Only the validated winner is encoded.
use super::{Delivery, Fabric, Mapping, Negotiated, Physical, Synthesis};
use crate::fabric::{
    description::Description,
    joint,
    profile::{self, Candidate, Profile, Targets},
    synth, timing, Circuit, Layout, PinMap,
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
}

fn counts(desc: &Description) -> BTreeMap<String, u64> {
    if let Some(pools) = desc.bindings["pools"].as_object().filter(|p| !p.is_empty()) {
        return pools
            .iter()
            .map(|(name, value)| (name.clone(), value.as_u64().expect("validated capacity")))
            .collect();
    }
    let supply = desc
        .device
        .sites
        .iter()
        .filter(|s| s.pad.is_none())
        .flat_map(|s| s.resources.iter())
        .collect::<BTreeSet<_>>();
    BTreeMap::from([("core".to_owned(), supply.len() as u64)])
}

fn key(name: &str, desc: &Description, layout: &Layout) -> String {
    let sites = layout
        .sites
        .iter()
        .map(|&i| desc.device.sites[i].name.as_str())
        .collect::<Vec<_>>();
    let mut routes = Vec::new();
    for (&net, hops) in &layout.routes {
        let mut path = hops.clone();
        path.sort_unstable();
        routes.push((net, path));
    }
    json!([name, sites, routes]).to_string()
}

fn usage(
    desc: &Description,
    circuit: &Circuit,
    layout: &Layout,
    bits: &[u8],
) -> Result<BTreeMap<String, u64>, String> {
    let mut used = if desc.bindings.is_null() {
        BTreeMap::new()
    } else {
        joint::verify_bits(
            circuit,
            &desc.device,
            &desc.graph,
            layout,
            &desc.bindings,
            bits,
        )?
    };
    if used.is_empty() {
        // configure_indexed has independently ruled out shared exclusive IDs.
        let units = layout
            .sites
            .iter()
            .map(|&i| &desc.device.sites[i])
            .filter(|s| s.pad.is_none())
            .map(|s| s.resources.len() as u64)
            .sum();
        used.insert("core".into(), units);
    }
    Ok(used)
}

fn peak(occupied: &BTreeMap<String, u64>, targets: &Targets) -> BigRational {
    occupied
        .iter()
        .filter(|(name, _)| targets.available[*name] != 0)
        .map(|(name, &n)| BigRational::new(n.into(), targets.available[name].into()))
        .max()
        .unwrap_or_else(BigRational::zero)
}

pub(super) fn choose(
    view: &Synthesis<'_>,
    desc: &Description,
    pins: &PinMap,
    seed: u64,
    profile: Option<Profile>,
) -> Result<Delivery, String> {
    let device = &desc.device;
    let graph = &desc.graph;
    let mut covers = synth::alternatives(view.design, device)?;
    let fabric = Fabric::new(device, graph);
    let mut targets = Targets::default();
    if profile.is_some() {
        targets.available = counts(desc);
    }
    let mut scores = Vec::new();
    let mut choices = Vec::new();
    let mut conflicts = Vec::new();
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
        let proposals = if desc.bindings.is_null() {
            let problem = Mapping {
                fabric: &fabric,
                circuit,
                pins,
            };
            problem
                .solve(&Negotiated, seed)
                .map(|p| joint::SearchReport {
                    layouts: vec![p.layout],
                    ..Default::default()
                })
        } else {
            joint::solve_indexed(
                circuit,
                device,
                graph,
                pins,
                &desc.bindings,
                seed,
                &fabric.incoming,
            )
        };
        let found = match proposals {
            Ok(found) => found,
            Err(e) => {
                conflicts.push(format!("{name}: {e}"));
                continue;
            }
        };
        exhaustive &= found.exhaustive;
        for layout in found.layouts {
            let checked = Physical {
                problem: Mapping {
                    fabric: &fabric,
                    circuit,
                    pins,
                },
                layout,
            }
            .verify()?;
            let occupied = usage(desc, circuit, checked.layout(), &checked.bits)?;
            let analysis = match timing::analyze_bound(
                device,
                graph,
                circuit,
                checked.layout(),
                view.timing,
                &desc.bindings,
            ) {
                Ok(analysis) => analysis,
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
                });
            }
            let key = key(name, desc, checked.layout());
            if !seen.insert(key.clone()) {
                continue;
            }
            let objectives = timing::objectives(&analysis)?;
            for (endpoint, scale) in objectives.required {
                if let Some(earlier) = targets.reference_ps.insert(endpoint.clone(), scale.clone())
                {
                    if earlier != scale {
                        return Err(format!("inconsistent timing budget at {endpoint}"));
                    }
                }
            }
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
    let mut result = profile::select(profile.expect("ranking requested"), &targets, &scores)?;
    let Some(winner) = result.winner else {
        return Err(format!("no eligible candidate: {}", result.report));
    };
    let Choice { cover, layout } = choices.swap_remove(winner);
    let (mapping, circuit) = covers.swap_remove(cover);
    let checked = Physical {
        problem: Mapping {
            fabric: &fabric,
            circuit: &circuit,
            pins,
        },
        layout,
    }
    .verify()?;
    let analysis = timing::analyze_bound(
        device,
        graph,
        &circuit,
        checked.layout(),
        view.timing,
        &desc.bindings,
    )?;
    let image = checked.encode()?;
    let layout = checked.physical.layout;
    result.report["mapping_failures"] = json!(conflicts);
    result.report["layouts_exhaustive"] = json!(exhaustive);
    Ok(Delivery {
        circuit,
        layout,
        analysis,
        image,
        mapping,
        optimization: result.report,
    })
}
