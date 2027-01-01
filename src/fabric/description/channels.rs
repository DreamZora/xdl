//! A local channel is a named cross-section of physical conductors, not a
//! second set of area claims. A long wire can cross several such sections.
use super::{check_name, Source};
use crate::fabric::Wire;
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, HashMap, HashSet};

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(in crate::fabric) struct Channel<W> {
    pub region: String,
    pub capacity: u32,
    pub wires: Vec<W>,
}

impl Source {
    pub(super) fn lower_channels(&self) -> Result<BTreeMap<String, Channel<Wire>>, String> {
        let wires: HashMap<_, _> = self
            .wires
            .iter()
            .enumerate()
            .map(|(id, name)| (name.as_str(), id as Wire))
            .collect();
        let regions: HashSet<_> = self.regions.iter().map(String::as_str).collect();
        let mut result = BTreeMap::new();
        for (name, channel) in &self.channels {
            check_name("channel", name)?;
            if !regions.contains(channel.region.as_str()) {
                return Err(format!(
                    "channel {name:?}: unknown region {:?}",
                    channel.region
                ));
            }
            if channel.capacity == 0 || channel.capacity as usize != channel.wires.len() {
                return Err(format!(
                    "channel {name:?}: capacity must equal the positive conductor count"
                ));
            }
            let mut seen = HashSet::new();
            let mut members = Vec::new();
            for wire in &channel.wires {
                let &id = wires
                    .get(wire.as_str())
                    .ok_or_else(|| format!("channel {name:?}: unknown wire {wire:?}"))?;
                if !seen.insert(id) {
                    return Err(format!("channel {name:?}: duplicate wire {wire:?}"));
                }
                members.push(id);
            }
            result.insert(
                name.clone(),
                Channel {
                    region: channel.region.clone(),
                    capacity: channel.capacity,
                    wires: members,
                },
            );
        }
        Ok(result)
    }
}
