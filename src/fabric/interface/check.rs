//! Compile names and prove each dedicated connection from the named physical
//! source pin to its destination. Availability of these switches together is
//! a placement, configuration and resource question, not inferred here.
use super::{Device, Interfaces, Mode, Path, PinMap, Role, Value};
use crate::fabric::{Site, Wire};
use serde::{Deserialize, Serialize};
use serde_json::json;
use std::collections::{BTreeMap, HashMap, HashSet};

fn name(value: &str) -> Result<(), String> {
    if value.is_empty() || value.trim() != value || value.chars().any(char::is_control) {
        return Err(format!("invalid interface name {value:?}"));
    }
    Ok(())
}

#[derive(Default, Deserialize, Serialize)]
pub(super) struct Routes {
    pub inputs: BTreeMap<String, PinMap>,
    pub switches: BTreeMap<String, (Wire, usize)>,
}

struct Package<'a> {
    sites: HashMap<&'a str, (usize, &'a Site)>,
    switches: HashMap<&'a str, &'a Value>,
    declarations: &'a Value,
}

impl Package<'_> {
    fn site(&self, name: &str) -> Result<&Site, String> {
        self.sites
            .get(name)
            .map(|(_, site)| *site)
            .ok_or_else(|| format!("unknown site {name}"))
    }

    fn connect(&self, path: &Path, input: &str, routes: &mut Routes) -> Result<(), String> {
        let driver = self.site(&path.from)?;
        let target = self.site(&path.to)?;
        let mut wire = *driver
            .pins
            .get("O")
            .or_else(|| driver.pins.get("Q"))
            .ok_or_else(|| format!("{} cannot drive a path", path.from))?;
        let mut inverted = false;
        let mut seen = HashSet::from([wire]);
        for name in &path.via {
            let switch = self
                .switches
                .get(name.as_str())
                .ok_or_else(|| format!("unknown switch {name}"))?;
            if switch["from"] != wire {
                return Err(format!("disconnected switch {name} from {}", path.from));
            }
            routes.switches.insert(
                name.clone(),
                (wire, switch["index"].as_u64().unwrap() as usize),
            );
            wire = switch["to"].as_u64().unwrap() as Wire;
            if !seen.insert(wire) {
                return Err(format!("cycle through switch {name}"));
            }
            inverted ^= switch["invert"] == true;
        }
        if inverted || wire != target.pins[input] {
            return Err(format!(
                "unreachable or inverted path {} -> {}.{}",
                path.from, path.to, path.pin
            ));
        }
        routes
            .inputs
            .entry(path.to.clone())
            .or_default()
            .insert(path.pin.clone(), input.into());
        Ok(())
    }

    fn physical(&self, site: &str, pin: &str) -> &str {
        let (id, _) = self.sites[site];
        let mode = self.declarations["sites"][id]["mode"].as_str().unwrap();
        self.declarations["modes"][mode]["ports"][pin]
            .as_str()
            .unwrap()
    }
}

impl Interfaces {
    /// Require the same bank facts as the clock network wherever they overlap.
    pub(in crate::fabric) fn install(
        &self,
        device: &Device,
        bindings: &mut Value,
    ) -> Result<(), String> {
        let package = Package {
            sites: device
                .sites
                .iter()
                .enumerate()
                .map(|(i, s)| (s.name.as_str(), (i, s)))
                .collect(),
            switches: bindings["switches"]
                .as_array()
                .unwrap()
                .iter()
                .map(|s| (s["name"].as_str().unwrap(), s))
                .collect(),
            declarations: bindings,
        };
        let pads: HashSet<_> = device
            .sites
            .iter()
            .filter_map(|site| site.pad.as_ref())
            .collect();
        for (pad, bank) in &self.banks {
            name(bank)?;
            if !pads.contains(pad) {
                return Err(format!("unknown interface pad {pad}"));
            }
            if bindings["scenarios"]["network"]["banks"][pad]
                .as_str()
                .is_some_and(|clock_bank| clock_bank != bank)
            {
                return Err(format!("clock and interface banks disagree at pad {pad}"));
            }
        }
        let mut partners = HashSet::new();
        for (p, n) in &self.pairs {
            if !self.banks.contains_key(p)
                || self.banks.get(p) != self.banks.get(n)
                || !partners.insert(p)
                || !partners.insert(n)
            {
                return Err(format!("invalid or overlapping differential pair {p}/{n}"));
            }
        }
        for (key, reason) in &self.blocked {
            name(key)?;
            if reason.trim().is_empty() || self.modes.contains_key(key) {
                return Err(format!("invalid or conflicting blocked interface {key}"));
            }
        }
        let mut routes = Routes::default();
        let mut paired = HashMap::new();
        for (key, mode) in &self.modes {
            name(key)?;
            mode.validate(self, &package, &mut routes)
                .map_err(|e| format!("interface {key}: {e}"))?;
            for port in mode.ports.values() {
                if paired
                    .insert(&port.site, port.differential)
                    .is_some_and(|p| p != port.differential)
                {
                    return Err(format!(
                        "site {} cannot be both differential and single-ended",
                        port.site
                    ));
                }
            }
        }
        bindings["interfaces"] = json!(self);
        bindings["interface_routes"] = json!(routes);
        Ok(())
    }
}

impl Mode {
    fn validate(
        &self,
        spec: &Interfaces,
        package: &Package<'_>,
        routes: &mut Routes,
    ) -> Result<(), String> {
        if self.model.is_empty() {
            return Err("missing digital model".into());
        }
        let mut roles = HashMap::new();
        let mut pads = HashSet::new();
        let mut outputs = Vec::new();
        for (key, port) in &self.ports {
            name(key)?;
            let site = package.site(&port.site)?;
            let pad = site
                .pad
                .as_ref()
                .ok_or_else(|| format!("{key}: expected I/O site"))?;
            let kind = match port.role {
                Role::Clock => "clock",
                Role::Reset | Role::Input => "input",
                Role::Output => {
                    if port.shared {
                        return Err(format!("{key}: cannot share an output"));
                    }
                    outputs.push(port.site.as_str());
                    "output"
                }
            };
            if site.kind != kind || !pads.insert(pad) {
                return Err(format!("{key}: wrong direction or duplicate pad {pad}"));
            }
            if spec.banks.get(pad) != Some(&port.bank) {
                return Err(format!("{key}: pad {pad} not in bank {}", port.bank));
            }
            if port.differential {
                let mate = spec
                    .pairs
                    .get(pad)
                    .ok_or_else(|| format!("{key}: no differential partner for {pad}"))?;
                if !pads.insert(mate) {
                    return Err(format!(
                        "{key}: differential partner {mate} already occupied"
                    ));
                }
            }
            roles.insert(port.site.as_str(), port.role);
        }
        let mut resources = HashSet::new();
        let mut fixed = HashSet::new();
        for key in &self.model {
            let site = package.site(key)?;
            if !crate::fabric::DFF.contains(&site.kind.as_str())
                && !site.kind.starts_with("adff_")
                && !site.kind.starts_with("truth:")
            {
                return Err(format!("{key}: expected a register or fixed digital model"));
            }
            if site.kind.starts_with("truth:") {
                fixed.insert(key.as_str());
            }
            if roles.insert(key, Role::Input).is_some() {
                return Err(format!("duplicate model site {key}"));
            }
            let (id, _) = package.sites[key.as_str()];
            for resource in package.declarations["sites"][id]["resources"]
                .as_array()
                .unwrap()
            {
                if !resources.insert(resource.as_str().unwrap()) {
                    return Err(format!("{key}: model reuses resource {resource}"));
                }
            }
        }
        for channel in &self.channels {
            if !resources.remove(channel.as_str()) {
                return Err(format!("duplicate or unoccupied channel {channel}"));
            }
        }

        let mut pending = HashMap::new();
        for &key in roles.keys() {
            for logical in package.site(key)?.pins.keys() {
                if !matches!(logical.as_str(), "Q" | "O") {
                    pending.insert((key, package.physical(key, logical)), logical.as_str());
                }
            }
        }
        let mut drivers = HashMap::<&str, Vec<&str>>::new();
        for path in &self.paths {
            let source = roles
                .get(path.from.as_str())
                .ok_or_else(|| format!("unknown driver {}", path.from))?;
            let input = pending
                .remove(&(path.to.as_str(), path.pin.as_str()))
                .ok_or_else(|| format!("unknown or duplicate input {}.{}", path.to, path.pin))?;
            let required = match input {
                "CLK" => Role::Clock,
                "ARST" => Role::Reset,
                _ => Role::Input,
            };
            if *source != required {
                return Err(format!(
                    "{}: wrong role for {}.{} ({input})",
                    path.from, path.to, path.pin
                ));
            }
            package.connect(path, input, routes)?;
            drivers.entry(&path.to).or_default().push(&path.from);
        }
        if let Some((site, pin)) = pending.keys().min() {
            return Err(format!("missing model input {site}.{pin}"));
        }
        check_feedback(&fixed, &drivers)?;
        let mut live = HashSet::new();
        while let Some(site) = outputs.pop() {
            if live.insert(site) {
                if let Some(sources) = drivers.get(site) {
                    outputs.extend(sources);
                }
            }
        }
        if let Some(site) = roles.keys().filter(|&&s| !live.contains(s)).min() {
            return Err(format!("{site}: no path to a model output"));
        }
        Ok(())
    }
}

fn check_feedback(fixed: &HashSet<&str>, drivers: &HashMap<&str, Vec<&str>>) -> Result<(), String> {
    // State breaks feedback. Only the graph induced by fixed gates must
    // be acyclic, even if all its outputs reach a package pin.
    let mut remaining = HashMap::new();
    let mut loads = HashMap::<&str, Vec<&str>>::new();
    for &gate in fixed {
        for &source in drivers.get(gate).into_iter().flatten() {
            if fixed.contains(source) {
                *remaining.entry(gate).or_insert(0usize) += 1;
                loads.entry(source).or_default().push(gate);
            }
        }
    }
    let mut ready: Vec<_> = fixed
        .iter()
        .copied()
        .filter(|gate| !remaining.contains_key(gate))
        .collect();
    while let Some(gate) = ready.pop() {
        for &sink in loads.get(gate).into_iter().flatten() {
            let count = remaining.get_mut(sink).unwrap();
            *count -= 1;
            if *count == 0 {
                ready.push(sink);
            }
        }
    }
    if remaining.values().any(|count| *count > 0) {
        return Err("combinational cycle in digital model".into());
    }
    Ok(())
}
