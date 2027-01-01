//! Explicit hard endpoints. A mode is a closed graph of real sites and
//! directed connections, not a label attached to an arbitrary placement.
mod check;

use super::{Cell, Circuit, Device, Layout, PinMap};
use check::Routes;
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Interfaces {
    banks: PinMap,
    #[serde(default)]
    pairs: PinMap,
    #[serde(default)]
    blocked: PinMap,
    modes: BTreeMap<String, Mode>,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Mode {
    channels: Vec<String>,
    ports: BTreeMap<String, Port>,
    model: Vec<String>,
    paths: Vec<Path>,
}

#[derive(Clone, Copy, PartialEq, Eq, Deserialize, Serialize)]
#[serde(rename_all = "lowercase")]
enum Role {
    Clock,
    Reset,
    Input,
    Output,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Port {
    site: String,
    role: Role,
    bank: String,
    #[serde(default)]
    differential: bool,
    #[serde(default)]
    shared: bool,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Path {
    from: String,
    to: String,
    pin: String,
    #[serde(default)]
    via: Vec<String>,
}

/// Board ownership is independent of the package and design. Use the same
/// duplicate-key checks for interface assignments as for ordinary pad maps.
#[derive(Default, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Bindings {
    #[serde(deserialize_with = "super::unique_pins")]
    modes: BTreeMap<String, Ports>,
    #[serde(default)]
    reserved: Vec<String>,
}

#[derive(Deserialize, Serialize)]
struct Ports(#[serde(deserialize_with = "super::unique_pins")] PinMap);

impl Interfaces {
    fn read(bindings: &Value) -> Result<Self, String> {
        let data = bindings
            .get("interfaces")
            .ok_or("no interfaces on this package")?;
        Self::deserialize(data).map_err(|e| format!("interfaces: {e}"))
    }

    fn mode(&self, name: &str) -> Result<&Mode, String> {
        if let Some(reason) = self.blocked.get(name) {
            return Err(format!("interface {name} blocked: {reason}"));
        }
        self.modes
            .get(name)
            .ok_or_else(|| format!("unknown interface mode {name}"))
    }
}

/// Check package bonding and conflicts before synthesis. No pad inferred from
/// the solver is used to establish a correct board assignment.
pub fn bind(bindings: &mut Value, pins: &PinMap, requests: Bindings) -> Result<(), String> {
    let device = Interfaces::read(bindings)?;
    let pads: HashMap<_, _> = bindings["sites"]
        .as_array()
        .ok_or("missing interface site declarations")?
        .iter()
        .filter_map(|site| Some((site["name"].as_str()?, site["pad"].as_str()?)))
        .collect();
    let mut occupied: HashSet<_> = pins.values().map(String::as_str).collect();
    for pad in &requests.reserved {
        if !device.banks.contains_key(pad) || !occupied.insert(pad) {
            return Err(format!("reserved pad {pad} is unknown or already occupied"));
        }
    }
    let mut channels = BTreeMap::new();
    let mut selected = BTreeSet::new();
    let mut owners = BTreeMap::<&str, &Port>::new();
    for (name, Ports(assignments)) in &requests.modes {
        let mode = device.mode(name)?;
        for channel in &mode.channels {
            if let Some(other) = channels.insert(channel, name) {
                return Err(format!(
                    "interface {name}: channel {channel} already occupied by {other}"
                ));
            }
        }
        for site in &mode.model {
            if !selected.insert(site) {
                return Err(format!(
                    "interface {name}: model site {site} already occupied"
                ));
            }
        }
        if !assignments.keys().eq(mode.ports.keys()) {
            return Err(format!(
                "interface {name}: expected ports {:?}, got {:?}",
                mode.ports.keys(),
                assignments.keys()
            ));
        }
        for (key, port) in &mode.ports {
            let &pad = pads
                .get(port.site.as_str())
                .ok_or_else(|| format!("interface {name}.{key}: missing I/O site {}", port.site))?;
            let signal = &assignments[key];
            if pins.get(signal).map(String::as_str) != Some(pad) {
                return Err(format!(
                    "interface {name}.{key}: expected pad {pad}, got {signal} on {:?}",
                    pins.get(signal)
                ));
            }
            if let Some(previous) = owners.insert(pad, port) {
                if !previous.shared
                    || !port.shared
                    || previous.site != port.site
                    || previous.role != port.role
                {
                    return Err(format!("interface {name}.{key}: cannot share pad {pad}"));
                }
            } else if port.differential {
                let mate = device
                    .pairs
                    .get(pad)
                    .ok_or_else(|| format!("interface {name}.{key}: missing partner for {pad}"))?;
                if occupied.contains(mate.as_str()) {
                    return Err(format!("interface {name}.{key}: differential partner {mate} of {pad} already occupied"));
                }
            }
        }
    }
    bindings["interface_bindings"] = json!(requests);
    Ok(())
}

struct Placement<'a> {
    cells: HashMap<&'a str, &'a Cell>,
    layout: &'a Layout,
    required: Routes,
}

impl Placement<'_> {
    fn check(&self, mode: &Mode, assignments: &PinMap) -> Result<(), String> {
        let placed = |site: &str| {
            self.cells
                .get(site)
                .copied()
                .ok_or_else(|| format!("required site {site} not placed"))
        };
        for (name, port) in &mode.ports {
            let cell = placed(&port.site)?;
            if assignments.get(name) != Some(&cell.name) {
                return Err(format!(
                    "{name}: unexpected signal {} at {}",
                    cell.name, port.site
                ));
            }
        }
        for path in &mode.paths {
            let driver = placed(&path.from)?;
            let sink = placed(&path.to)?;
            let input = self
                .required
                .inputs
                .get(&path.to)
                .and_then(|pins| pins.get(&path.pin))
                .ok_or("missing interface input binding")?;
            let net = driver.outputs.values().next().ok_or("no model driver")?;
            if sink.inputs.get(input) != Some(net) {
                return Err(format!("{} must drive {}.{}", path.from, path.to, path.pin));
            }
            for switch in &path.via {
                let hop = self
                    .required
                    .switches
                    .get(switch)
                    .ok_or("missing interface switch binding")?;
                if !self
                    .layout
                    .routes
                    .get(net)
                    .is_some_and(|tree| tree.contains(hop))
                {
                    return Err(format!(
                        "missing required switch {switch} for {}.{}",
                        path.to, path.pin
                    ));
                }
            }
        }
        Ok(())
    }
}

/// Recheck the chosen model, ports, nets and dedicated paths against the
/// original constraints after Device::configure has certified the routing.
pub fn verify(
    device: &Device,
    bindings: &Value,
    circuit: &Circuit,
    layout: &Layout,
) -> Result<(), String> {
    if bindings.get("interfaces").is_none() && bindings.get("interface_bindings").is_none() {
        return Ok(());
    }
    let interfaces = Interfaces::read(bindings)?;
    let requests = bindings
        .get("interface_bindings")
        .map(Bindings::deserialize)
        .transpose()
        .map_err(|e| format!("interface bindings: {e}"))?
        .unwrap_or_default();
    let mut cells = HashMap::new();
    for (cell, &index) in circuit.cells.iter().zip(&layout.sites) {
        let site = device.sites.get(index).ok_or("invalid site index")?;
        cells.insert(site.name.as_str(), cell);
    }
    let required = Routes::deserialize(&bindings["interface_routes"])
        .map_err(|e| format!("interface routes: {e}"))?;
    let placed = Placement {
        cells,
        layout,
        required,
    };
    let mut selected = BTreeSet::new();
    for (name, Ports(assignments)) in &requests.modes {
        let mode = interfaces.mode(name)?;
        placed
            .check(mode, assignments)
            .map_err(|e| format!("interface {name}: {e}"))?;
        selected.extend(mode.model.iter());
        selected.extend(mode.ports.values().map(|p| &p.site));
    }
    // Dedicated cells and differential I/O modes cannot become ordinary
    // logic/pads merely because no endpoint was requested.
    for mode in interfaces.modes.values() {
        let pairs = mode
            .ports
            .values()
            .filter(|p| p.differential)
            .map(|p| &p.site);
        for site in mode.model.iter().chain(pairs) {
            if placed.cells.contains_key(site.as_str()) && !selected.contains(site) {
                return Err(format!("site {site} requires explicit interface binding"));
            }
        }
    }
    Ok(())
}
