//! Schema 2: a self-contained, named fabric. Only data enters this compiler;
//! board pins, designs, solver state and search policy are not device facts.
pub(super) mod channels;
mod groups;
mod logic;
pub(super) mod memory;
mod modes;
pub(super) mod products;
mod resources;
mod tree;

use super::{encode, timing, Device, Graph};
use logic::Budget;
use modes::{Compiled, Mode};
use resources::{Claims, Resources, Site, Switch};
use serde::Deserialize;
use serde_json::{json, Value};
use std::collections::{BTreeMap, HashSet};
use toml::Spanned;

#[derive(Debug)]
pub struct Description {
    pub device: Device,
    pub graph: Graph,
    /// Source identities and physical-to-logical bindings for this graph only.
    pub bindings: Value,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Source {
    schema: u32,
    part: String,
    package: String,
    revision: String,
    #[serde(default)]
    requires: Vec<String>,
    wires: Vec<String>,
    resources: Vec<String>,
    #[serde(default)]
    regions: Vec<String>,
    #[serde(default)]
    pools: Claims,
    #[serde(default)]
    channels: BTreeMap<String, channels::Channel<String>>,
    bits: u32,
    #[serde(default)]
    ones: Vec<u32>,
    #[serde(default)]
    groups: Vec<groups::Group>,
    zero_reset: Option<String>,
    timing_source: Option<String>,
    modes: BTreeMap<String, Spanned<Mode>>,
    #[serde(default)]
    tile_types: BTreeMap<String, Spanned<resources::Tile>>,
    #[serde(default)]
    tiles: Vec<Spanned<resources::Instance>>,
    sites: Vec<Spanned<Site>>,
    #[serde(default)]
    switches: Vec<Spanned<Switch>>,
    recipe: encode::Recipe,
    scenarios: Option<timing::Scenarios>,
    interfaces: Option<super::interface::Interfaces>,
}

fn check_name(kind: &str, name: &str) -> Result<(), String> {
    if name.is_empty() || name.trim() != name || name.chars().any(char::is_control) {
        Err(format!("invalid {kind} name {name:?}"))
    } else {
        Ok(())
    }
}

fn names<'a>(kind: &str, items: &'a [String]) -> Result<BTreeMap<&'a str, u32>, String> {
    let mut index = BTreeMap::new();
    for (i, name) in items.iter().enumerate() {
        check_name(kind, name)?;
        if index.insert(name.as_str(), i as u32).is_some() {
            return Err(format!("duplicate {kind} {name:?}"));
        }
    }
    Ok(index)
}

impl Source {
    fn validate(&self) -> Result<(), String> {
        if self.schema != 2 {
            return Err(format!("expected schema 2, got {}", self.schema));
        }
        for capability in names("capability", &self.requires)?.keys() {
            match *capability {
                "logic" | "routing" | "fixed" | "register" | "timing" | "scenarios" | "regions"
                | "pools" | "channels" | "groups" | "frames" | "product" | "memory"
                | "interfaces" | "table_tree" | "registered_table" | "tiles" => (),
                _ => return Err(format!("unknown required capability {capability:?}")),
            }
        }

        check_name("part", &self.part)?;
        check_name("package", &self.package)?;
        check_name("revision", &self.revision)?;
        if let Some(source) = &self.timing_source {
            check_name("timing_source", source)?;
        }
        if let Some(source) = &self.zero_reset {
            check_name("zero_reset", source)?;
        } else if let Some(i) = self
            .recipe
            .frames
            .iter()
            .position(|frame| frame.source.is_some() && (frame.when.is_some() || frame.trim))
        {
            return Err(format!(
                "recipe: frame {i}: omitting configuration bytes requires a zero_reset source"
            ));
        }
        if (self.tiles.is_empty() && (self.sites.is_empty() || self.wires.is_empty()))
            || self.bits == 0
        {
            return Err("expected nonempty sites, wires and configuration memory".into());
        }
        if self.bits > 128 * 1024 * 1024 || self.wires.len() > 16 * 1024 * 1024 {
            return Err("resource graph exceeds allocation budget".into());
        }
        let mut defaults = HashSet::new();
        for &bit in &self.ones {
            if bit >= self.bits || !defaults.insert(bit) {
                return Err(format!("ones: duplicate or out-of-range address {bit}"));
            }
        }
        for (pool, &capacity) in &self.pools {
            check_name("pool", pool)?;
            if capacity == 0 {
                return Err(format!("pool {pool:?} has zero capacity"));
            }
        }
        Ok(())
    }

    fn lower(mut self, text: &str) -> Result<Description, String> {
        self.validate()?;
        let breaks: Vec<_> = text.match_indices('\n').map(|(i, _)| i).collect();
        let line = |at| breaks.partition_point(|&i| i < at) + 1;
        if !self.tiles.is_empty() || !self.tile_types.is_empty() {
            self.expand_tiles(line)?;
        }
        let mut budget = Budget::new();
        let mut modes = BTreeMap::new();
        let mut records = serde_json::Map::new();
        for (name, span) in &self.modes {
            let n = line(span.span().start);
            check_name("mode", name)?;
            let source = span.get_ref();
            let mode = source
                .compile(&mut budget, self.timing_source.is_some(), &|offset| {
                    self.table_alias(name, offset, line)
                })
                .map_err(|e| format!("line {n}: mode {name:?}: {e}"))?;
            records.insert(
                name.clone(),
                json!({
                    "line":n, "kind":mode.kind, "ports":mode.ports, "timing":mode.timing,
                    "declaration":source,
                }),
            );
            modes.insert(name.as_str(), mode);
        }

        let mut resources = Resources::new(&self)?;
        let mut sites = vec![];
        let mut site_bindings = Vec::new();
        let mut lut_inputs = 0;
        for span in &self.sites {
            let n = line(span.span().start);
            let site = span.get_ref();
            let mode = modes.get(site.mode.as_str()).ok_or_else(|| {
                format!(
                    "line {n}: site {:?}: unknown mode {:?}",
                    site.name, site.mode
                )
            })?;
            let placed = resources
                .site(site, mode, &mut budget)
                .map_err(|e| format!("line {n}: site {:?}: {e}", site.name))?;
            if mode.kind == "lut" {
                lut_inputs = lut_inputs.max(mode.ports.len() - 1);
            }
            sites.push(placed);
            let mut record = json!(site);
            record["line"] = json!(n);
            site_bindings.push(record);
        }
        self.expand_groups(&mut sites, &mut budget)?;
        resources::check_selectors(&sites, &site_bindings)?;
        let mut graph = Graph {
            edges: vec![vec![]; self.wires.len()],
            writes: vec![],
        };
        let mut switches = Vec::new();
        for span in &self.switches {
            let n = line(span.span().start);
            let switch = span.get_ref();
            let mut record = resources
                .switch(switch, &mut graph)
                .map_err(|e| format!("line {n}: switch {:?}: {e}", switch.name))?;
            record["line"] = json!(n);
            switches.push(record);
        }

        products::validate_links(&sites, &graph)?;

        // An all-set bank activates every condition and exercises the largest
        // payload in each frame. Do not defer malformed ranges to a design.
        encode::encode(&vec![1; self.bits as usize], &self.recipe)
            .map_err(|e| format!("recipe: {e}"))?;
        let mut bindings = json!({
            "schema": self.schema, "revision": self.revision, "requires": self.requires,
            "wires": self.wires, "resources": self.resources, "regions": self.regions,
            "pools": self.pools, "modes": records, "sites": site_bindings, "switches": switches,
        });
        if !self.channels.is_empty() {
            bindings["channels"] = json!(self.lower_channels()?);
        }
        if !self.groups.is_empty() {
            bindings["groups"] = json!(self.groups);
        }
        if let Some(source) = self.zero_reset {
            bindings["zero_reset"] = json!(source);
        }
        let timing = common_timing(&modes, &self.sites, self.timing_source.unwrap_or_default());
        let device = Device {
            schema: self.schema,
            part: self.part,
            package: self.package,
            revision: self.revision,
            // Inline switches are covered by the lock on the original TOML.
            switches_sha256: String::new(),
            wires: self.wires.len() as u32,
            bits: self.bits,
            ones: self.ones,
            sites,
            recipe: self.recipe,
            timing,
            lut_inputs,
        };
        if let Some(scenarios) = self.scenarios {
            bindings["scenarios"] = serde_json::to_value(&scenarios).map_err(|e| e.to_string())?;
            scenarios.validate(&device, &bindings)?;
        }
        if let Some(interfaces) = self.interfaces {
            interfaces.install(&device, &mut bindings)?;
        }
        Ok(Description {
            device,
            graph,
            bindings,
        })
    }
}

// The legacy view is valid only where every materialized mode of a kind
// agrees. Always retain individual mode delays for selected-site analysis.
fn common_timing(
    modes: &BTreeMap<&str, Compiled>,
    sites: &[Spanned<Site>],
    source: String,
) -> timing::Model {
    let mut timing = timing::Model {
        source,
        ..Default::default()
    };
    let mut conflicts = HashSet::<&str>::new();
    let used: HashSet<_> = sites.iter().map(|s| s.get_ref().mode.as_str()).collect();
    for name in used {
        let mode = &modes[name];
        let current = &mode.timing;
        if let Some(previous) = timing.cells.get(&mode.kind) {
            if previous.setup != current.setup
                || previous.tcq != current.tcq
                || previous.comb != current.comb
            {
                conflicts.insert(&mode.kind);
            }
        } else {
            timing.cells.insert(mode.kind.clone(), current.clone());
        }
    }
    timing.cells.retain(|kind, t| {
        !(conflicts.contains(kind.as_str())
            || (t.setup.is_empty() && t.tcq.is_empty() && t.comb.is_empty()))
    });
    timing
}

/// Compile an entire device.toml before any design-specific search.
pub fn compile(text: &str) -> Result<Description, String> {
    let source: Source = toml::from_str(text).map_err(|e| format!("device.toml: {e}"))?;
    source.lower(text).map_err(|e| format!("device.toml: {e}"))
}
