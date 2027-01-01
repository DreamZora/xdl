//! Resolve local identities once at the input boundary. The rest of the
//! compiler only sees concrete sites and directed switches.
use super::{check_name, names, Setting, Site, Source, Switch};
use serde::Deserialize;
use std::collections::{BTreeMap, HashSet};
use toml::Spanned;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(in crate::fabric::description) struct Tile {
    ports: Vec<String>,
    wires: Vec<String>,
    resources: Vec<String>,
    #[serde(default)]
    sites: Vec<Spanned<Site>>,
    #[serde(default)]
    switches: Vec<Spanned<Switch>>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(in crate::fabric::description) struct Instance {
    name: String,
    kind: String,
    x: i32,
    y: i32,
    base: u32,
    ports: BTreeMap<String, String>,
}

// Charge for the declaration text and every expanded reference. Limiting
// only instance count would still allow a binding to amplify a long name.
struct Budget(usize);

impl Budget {
    fn take(&mut self, size: usize) -> Result<(), String> {
        self.0 = self
            .0
            .checked_sub(size)
            .ok_or("tile expansion budget exceeded")?;
        Ok(())
    }
}

impl Instance {
    fn qualify(&self, local: &str, budget: &mut Budget) -> Result<String, String> {
        check_name("local name", local)?;
        budget.take(self.name.len() + 1 + local.len())?;
        Ok(format!("{}.{}", self.name, local))
    }

    fn shift(&self, address: u32) -> Result<u32, String> {
        self.base
            .checked_add(address)
            .ok_or_else(|| format!("base {} + {address} overflows", self.base))
    }

    fn offsets(
        &self,
        settings: &mut [Setting],
        share: &mut Option<String>,
        budget: &mut Budget,
    ) -> Result<(), String> {
        for setting in settings {
            setting.bit = self.shift(setting.bit)?;
        }
        if let Some(key) = share {
            *key = self.qualify(key, budget)?;
        }
        Ok(())
    }

    fn expand(&self, tile: &Tile, source: &mut Source, budget: &mut Budget) -> Result<(), String> {
        let ports = names("tile port", &tile.ports)?;
        for key in self.ports.keys() {
            if !ports.contains_key(key.as_str()) {
                return Err(format!("unknown tile port {key:?}"));
            }
        }
        let mut wires = BTreeMap::new();
        for name in &tile.ports {
            let actual = self
                .ports
                .get(name)
                .ok_or_else(|| format!("missing tile port {name:?}"))?;
            check_name("port binding", actual)?;
            budget.take(actual.len())?;
            wires.insert(name.as_str(), actual.clone());
        }
        for name in &tile.wires {
            let wire = self.qualify(name, budget)?;
            if wires.insert(name.as_str(), wire.clone()).is_some() {
                return Err(format!("duplicate tile wire or port {name:?}"));
            }
            source.wires.push(wire);
        }
        let resources = names("tile resource", &tile.resources)?;
        for name in &tile.resources {
            source.resources.push(self.qualify(name, budget)?);
        }
        let mut connected = HashSet::new();
        let mut resolve = |name: &mut String, budget: &mut Budget| -> Result<(), String> {
            let target = wires
                .get(name.as_str())
                .ok_or_else(|| format!("unknown tile wire {name:?}"))?;
            budget.take(target.len())?;
            connected.insert(std::mem::replace(name, target.clone()));
            Ok(())
        };
        for span in &tile.sites {
            let mut site = span.get_ref().clone();
            site.name = self.qualify(&site.name, budget)?;
            if site.pad.is_some() {
                return Err(format!("{}: bind package pads outside tiles", site.name));
            }
            site.x = self.x.checked_add(site.x).ok_or("tile x overflow")?;
            site.y = self.y.checked_add(site.y).ok_or("tile y overflow")?;
            site.base = site.base.map(|a| self.shift(a)).transpose()?;
            for name in &mut site.resources {
                if !resources.contains_key(name.as_str()) {
                    return Err(format!("unknown tile resource {name:?}"));
                }
                *name = self.qualify(name, budget)?;
            }
            for name in site.pins.values_mut() {
                resolve(name, budget)?;
            }
            self.offsets(&mut site.writes, &mut site.share, budget)?;
            source.sites.push(Spanned::new(span.span(), site));
        }
        for span in &tile.switches {
            let mut edge = span.get_ref().clone();
            edge.name = self.qualify(&edge.name, budget)?;
            resolve(&mut edge.from, budget)?;
            resolve(&mut edge.to, budget)?;
            self.offsets(&mut edge.writes, &mut edge.share, budget)?;
            source.switches.push(Spanned::new(span.span(), edge));
        }
        for port in &tile.ports {
            if !connected.contains(port) {
                return Err(format!("unused tile port {port:?}"));
            }
        }
        Ok(())
    }
}

impl Source {
    pub(in crate::fabric::description) fn expand_tiles(
        &mut self,
        line: impl Fn(usize) -> usize,
    ) -> Result<(), String> {
        let types = std::mem::take(&mut self.tile_types);
        for (key, decl) in &types {
            check_name("tile type", key)?;
            let tile = decl.get_ref();
            if tile.sites.is_empty() && tile.switches.is_empty() {
                return Err(format!("tile type {key:?}: expected sites or switches"));
            }
        }
        let mut budget = Budget(64 * 1024 * 1024);
        let mut used = HashSet::new();
        let mut instances = HashSet::new();
        let outer: HashSet<_> = self.wires.iter().cloned().collect();
        let resources: HashSet<_> = self.resources.iter().map(String::as_str).collect();
        for span in &self.sites {
            let site = span.get_ref();
            for resource in &site.resources {
                if !resources.contains(resource.as_str()) {
                    return Err(format!(
                        "site {:?}: unknown outer resource {resource:?}",
                        site.name
                    ));
                }
            }
        }
        let endpoints = self
            .sites
            .iter()
            .flat_map(|s| s.get_ref().pins.values())
            .chain(
                self.switches
                    .iter()
                    .flat_map(|s| [&s.get_ref().from, &s.get_ref().to]),
            );
        for wire in endpoints {
            if !outer.contains(wire) {
                return Err(format!("unknown outer wire {wire:?}"));
            }
        }
        let external_shares: HashSet<_> = self
            .sites
            .iter()
            .filter_map(|s| s.get_ref().share.clone())
            .chain(
                self.switches
                    .iter()
                    .filter_map(|s| s.get_ref().share.clone()),
            )
            .collect();
        let site_count = self.sites.len();
        let switch_count = self.switches.len();
        for span in std::mem::take(&mut self.tiles) {
            let n = line(span.span().start);
            let item = span.into_inner();
            let name = &item.name;
            check_name("tile instance", name)?;
            if name.contains('.') {
                return Err(format!(
                    "line {n}: tile instance {name:?} cannot contain '.'"
                ));
            }
            if !instances.insert(name.clone()) {
                return Err(format!("line {n}: duplicate tile {name:?}"));
            }
            let (key, decl) = types.get_key_value(&item.kind).ok_or_else(|| {
                format!("line {n}: tile {name:?}: unknown tile type {:?}", item.kind)
            })?;
            used.insert(key);
            for wire in item.ports.values() {
                if !outer.contains(wire) {
                    return Err(format!(
                        "line {n}: tile {name:?}: unknown external wire {wire:?}"
                    ));
                }
            }
            budget
                .take(decl.span().len())
                .and_then(|()| item.expand(decl.get_ref(), self, &mut budget))
                .map_err(|e| format!("line {n}: tile {name:?} ({key}): {e}"))?;
        }
        for key in types.keys() {
            if !used.contains(key) {
                return Err(format!("unused tile type {key:?}"));
            }
        }
        let mut shares = self.sites[site_count..]
            .iter()
            .filter_map(|s| s.get_ref().share.as_ref())
            .chain(
                self.switches[switch_count..]
                    .iter()
                    .filter_map(|s| s.get_ref().share.as_ref()),
            );
        if let Some(key) = shares.find(|k| external_shares.contains(*k)) {
            return Err(format!("tile share {key:?} conflicts with outer share"));
        }
        if self.sites.is_empty() || self.wires.is_empty() || self.wires.len() > 16 * 1024 * 1024 {
            return Err("invalid site or wire count after tile expansion".into());
        }
        Ok(())
    }
}
