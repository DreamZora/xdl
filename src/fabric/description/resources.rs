use super::{check_name, logic, names, Budget, Compiled, Graph, Mode, Source};
use crate::fabric::{Edge, Site as PhysicalSite, Wire, Write};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::collections::{BTreeMap, HashMap, HashSet};
mod tiles;
pub(super) use tiles::{Instance, Tile};

pub(super) type Claims = BTreeMap<String, u32>;

#[derive(Clone, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Setting {
    bit: u32,
    value: bool,
}

#[derive(Clone, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Site {
    pub name: String,
    pub mode: String,
    x: i32,
    y: i32,
    resources: Vec<String>,
    region: Option<String>,
    pad: Option<String>,
    pins: BTreeMap<String, String>,
    base: Option<u32>,
    #[serde(default)]
    writes: Vec<Setting>,
    #[serde(default)]
    claims: Claims,
    share: Option<String>,
}

#[derive(Clone, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Switch {
    pub name: String,
    from: String,
    to: String,
    #[serde(default)]
    invert: bool,
    #[serde(default)]
    delay_ps: u32,
    // Empty means unconditional; absence is not an implicit connection.
    writes: Vec<Setting>,
    #[serde(default)]
    claims: Claims,
    share: Option<String>,
}

pub(super) struct Resources<'a> {
    source: &'a Source,
    wires: BTreeMap<&'a str, Wire>,
    capacities: BTreeMap<&'a str, u32>,
    regions: BTreeMap<&'a str, u32>,
    shares: HashMap<&'a str, &'a Claims>,
    sites: HashSet<&'a str>,
    switches: HashSet<&'a str>,
}

impl<'a> Resources<'a> {
    pub fn new(source: &'a Source) -> Result<Self, String> {
        Ok(Self {
            source,
            wires: names("wire", &source.wires)?,
            capacities: names("resource", &source.resources)?,
            regions: names("region", &source.regions)?,
            shares: HashMap::new(),
            sites: HashSet::new(),
            switches: HashSet::new(),
        })
    }

    pub(super) fn contains(&self, resource: &str) -> bool {
        self.capacities.contains_key(resource)
    }

    fn claims(&mut self, claims: &'a Claims, share: Option<&'a str>) -> Result<(), String> {
        for (name, &count) in claims {
            let capacity = self
                .source
                .pools
                .get(name)
                .ok_or_else(|| format!("unknown pool {name:?}"))?;
            if count == 0 || count > *capacity {
                return Err(format!("pool {name:?}: claim {count}, capacity {capacity}"));
            }
        }
        if let Some(key) = share {
            check_name("share", key)?;
            if claims.is_empty() {
                return Err(format!("share {key:?} without claims"));
            }
            if self
                .shares
                .insert(key, claims)
                .is_some_and(|prior| prior != claims)
            {
                return Err(format!("incompatible claims for share {key:?}"));
            }
        }
        Ok(())
    }

    fn wire(&self, name: &str) -> Result<Wire, String> {
        self.wires
            .get(name)
            .copied()
            .ok_or_else(|| format!("unknown wire {name:?}"))
    }

    fn settings(&self, writes: &[Setting]) -> Result<Vec<Write>, String> {
        let mut used = HashSet::new();
        let mut result = vec![];
        for write in writes {
            if write.bit >= self.source.bits {
                return Err(format!("configuration bit {} out of range", write.bit));
            }
            if !used.insert(write.bit) {
                return Err(format!("duplicate write to bit {}", write.bit));
            }
            result.push(2 * write.bit + u32::from(write.value));
        }
        Ok(result)
    }

    pub fn site(
        &mut self,
        site: &'a Site,
        mode: &Compiled,
        budget: &mut Budget,
    ) -> Result<PhysicalSite, String> {
        check_name("site", &site.name)?;
        if !self.sites.insert(&site.name) {
            return Err("duplicate site".into());
        }
        if site.x.unsigned_abs() > 1_000_000 || site.y.unsigned_abs() > 1_000_000 {
            return Err("coordinate outside placement range".into());
        }
        if let Some(region) = &site.region {
            if !self.regions.contains_key(region.as_str()) {
                return Err(format!("unknown region {region:?}"));
            }
        }
        if site.pad.is_some() != mode.pad {
            return Err("pad required for I/O or clock only".into());
        }
        if let Some(pad) = &site.pad {
            check_name("pad", pad)?;
        }
        if site.resources.is_empty() {
            return Err("missing exclusive resource".into());
        }
        self.claims(&site.claims, site.share.as_deref())?;
        let mut resources = Vec::new();
        let mut occupied = HashSet::new();
        for name in &site.resources {
            let &id = self
                .capacities
                .get(name.as_str())
                .ok_or_else(|| format!("unknown resource {name:?}"))?;
            if !occupied.insert(id) {
                return Err(format!("repeated resource {name:?}"));
            }
            resources.push(id);
        }
        let mut pins = BTreeMap::new();
        for (logical, physical) in &mode.ports {
            let name = site
                .pins
                .get(physical)
                .ok_or_else(|| format!("missing pin {physical:?} for {logical}"))?;
            pins.insert(logical.clone(), self.wire(name)?);
        }
        if site.pins.len() > pins.len() {
            let name = site
                .pins
                .keys()
                .find(|pin| !mode.ports.values().any(|p| p == *pin))
                .unwrap();
            return Err(format!("unknown pin {name:?} for mode {:?}", site.mode));
        }

        let writes = self.settings(&site.writes)?;
        budget.charge(mode.rows)?;
        let mut params = Vec::new();
        if mode.fields.is_empty() {
            if site.base.is_some() {
                return Err("base without programmable fields".into());
            }
        } else {
            let base = site.base.ok_or("missing configuration base")?;
            let fixed: HashSet<_> = writes.iter().map(|w| w >> 1).collect();
            for field in &mode.fields {
                let addr = base
                    .checked_add(field.offset)
                    .filter(|&n| n < self.source.bits)
                    .ok_or_else(|| format!("base {base} + offset {} out of range", field.offset))?;
                if fixed.contains(&addr) {
                    return Err(format!("aliased parameter bit {addr}"));
                }
                params.push(vec![2 * addr + u32::from(!field.invert)]);
            }
        }
        Ok(PhysicalSite {
            name: site.name.clone(),
            kind: mode.kind.clone(),
            x: site.x,
            y: site.y,
            resources,
            pad: site.pad.clone(),
            pins,
            writes,
            params,
        })
    }

    pub fn switch(&mut self, switch: &'a Switch, graph: &mut Graph) -> Result<Value, String> {
        check_name("switch", &switch.name)?;
        if !self.switches.insert(&switch.name) {
            return Err("duplicate switch".into());
        }
        self.claims(&switch.claims, switch.share.as_deref())?;
        let from = self.wire(&switch.from)?;
        let to = self.wire(&switch.to)?;
        if from == to {
            return Err(format!("self-switch on wire {:?}", switch.from));
        }
        if switch.delay_ps != 0 && self.source.timing_source.is_none() {
            return Err("delay_ps requires timing_source".into());
        }
        let start = u32::try_from(graph.writes.len()).map_err(|_| "too many switch settings")?;
        let count = u32::try_from(switch.writes.len()).map_err(|_| "too many switch settings")?;
        start.checked_add(count).ok_or("too many switch settings")?;
        graph.writes.extend(self.settings(&switch.writes)?);
        let list = &mut graph.edges[from as usize];
        let index = list.len();
        list.push(Edge {
            to,
            start,
            count,
            invert: switch.invert,
            delay_ps: switch.delay_ps,
        });
        let mut binding = json!(switch);
        binding["from"] = json!(from);
        binding["to"] = json!(to);
        binding["index"] = json!(index);
        Ok(binding)
    }
}

impl Source {
    // On an invalid mode, there is no compiled graph to inspect. Relate its
    // first in-range instance to the declared rows, not to inferred writes.
    pub(super) fn table_alias(
        &self,
        mode: &str,
        offset: u32,
        line: impl Fn(usize) -> usize,
    ) -> String {
        use std::fmt::Write;
        let Some((first, bit)) = self.sites.iter().enumerate().find_map(|(i, span)| {
            let site = span.get_ref();
            let bit = site.base?.checked_add(offset)?;
            (site.mode == mode && bit < self.bits).then_some((i, bit))
        }) else {
            return String::new();
        };
        let mut note = format!("; declarations at configuration bit {bit}:");
        let mut budget = Budget::new();
        // Visit the failing instance before any unrelated or invalid modes.
        for span in self.sites[first..].iter().chain(&self.sites[..first]) {
            let site = span.get_ref();
            let Some(local) = site.base.and_then(|b| bit.checked_sub(b)) else {
                continue;
            };
            let Some(decl) = self.modes.get(&site.mode) else {
                continue;
            };
            let nodes = match decl.get_ref() {
                Mode::Logic { nodes, .. }
                | Mode::RegisteredTable { nodes, .. }
                | Mode::TableTree { nodes, .. } => nodes,
                _ => continue,
            };
            // Charge at least one operation per node. Even invalid,
            // uncompiled modes may be referenced at many sites.
            if budget.charge(nodes.len()).is_err() {
                note.push_str(" ... (diagnostic budget exhausted)");
                break;
            }
            for node in nodes {
                let logic::Node::Table {
                    name,
                    address,
                    offsets,
                    start,
                } = node
                else {
                    continue;
                };
                let Ok(count) = logic::rows(address.len()) else {
                    continue;
                };
                if budget.charge(count - 1).is_err() {
                    note.push_str(" ... (diagnostic budget exhausted)");
                    return note;
                }
                let Ok(positions) = logic::table_offsets(address, offsets.as_deref(), *start)
                else {
                    continue;
                };
                for (row, &position) in positions.iter().enumerate() {
                    if position != local {
                        continue;
                    }
                    if note.len() + site.name.len() + name.len() > 2048 {
                        note.push_str(" ... (more declarations)");
                        return note;
                    }
                    write!(
                        note,
                        " site {:?} (line {}), table {name:?} (mode line {}), physical row {row};",
                        site.name,
                        line(span.span().start),
                        line(decl.span().start)
                    )
                    .unwrap();
                }
            }
        }
        note
    }
}

// Two modes on the same exclusive terminals must have disjoint selector
// settings. Data bits are free variables, not proof that a mode was selected.
pub(super) fn check_selectors(sites: &[PhysicalSite], records: &[Value]) -> Result<(), String> {
    let mut groups = BTreeMap::<_, Vec<usize>>::new();
    for (index, site) in sites.iter().enumerate() {
        let mut resources = site.resources.clone();
        resources.sort_unstable();
        let mut wires: Vec<_> = site.pins.values().copied().collect();
        wires.sort_unstable();
        let peers = groups
            .entry((resources, wires, site.pad.as_deref()))
            .or_default();
        for &prior in peers.iter() {
            let other = &sites[prior];
            if site.kind == other.kind && site.pins == other.pins && site.params == other.params {
                continue;
            }
            if !site.writes.iter().any(|w| other.writes.contains(&(w ^ 1))) {
                return Err(format!(
                    "line {}: site {:?} has no distinguishing selector from {:?} (line {})",
                    records[index]["line"], site.name, other.name, records[prior]["line"]
                ));
            }
        }
        peers.push(index);
    }
    Ok(())
}
