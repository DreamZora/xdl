//! An inactive group contributes no writes. If any trigger is placed, every
//! member is programmed, even when the member itself has no user.
use super::{check_name, names, Budget, Source};
use crate::fabric::Site;
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, HashMap, HashSet};

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Group {
    name: String,
    triggers: Vec<String>,
    members: Vec<Member>,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Member {
    #[serde(skip_serializing_if = "Option::is_none")]
    site: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    resource: Option<String>,
    bit: u32,
    value: bool,
}

impl Source {
    // Lower to ordinary fixed writes before placement. Search, rollback,
    // origin lookup and independent route verification see the same claims.
    pub(super) fn expand_groups(
        &self,
        sites: &mut [Site],
        resources: &super::Resources<'_>,
        budget: &mut Budget,
    ) -> Result<(), String> {
        if self.groups.is_empty() {
            return Ok(());
        }
        let index: HashMap<_, _> = self
            .sites
            .iter()
            .enumerate()
            .map(|(i, site)| (site.get_ref().name.as_str(), i))
            .collect();
        let mut defined = HashSet::new();
        let mut affected = BTreeMap::<usize, Vec<&Group>>::new();
        for group in &self.groups {
            let name = &group.name;
            check_name("group", name)?;
            if !defined.insert(name) {
                return Err(format!("duplicate group {name:?}"));
            }
            if group.triggers.is_empty() || group.members.is_empty() {
                return Err(format!("group {name:?}: expected triggers and members"));
            }
            let mut members = HashSet::new();
            let mut bits = HashSet::new();
            for member in &group.members {
                match (member.site.as_deref(), member.resource.as_deref()) {
                    (Some(site), None) => {
                        if !index.contains_key(site) {
                            return Err(format!("group {name:?}: unknown member {site:?}"));
                        }
                        members.insert(site);
                    }
                    (None, Some(resource)) => {
                        // Ownership does not make a resource placeable or
                        // turn its name into a site trigger.
                        if !resources.contains(resource) {
                            return Err(format!(
                                "group {name:?}: unknown member resource {resource:?}"
                            ));
                        }
                    }
                    _ => {
                        return Err(format!(
                            "group {name:?}: bit {} requires exactly one of site or resource",
                            member.bit
                        ))
                    }
                }
                if member.bit >= self.bits || !bits.insert(member.bit) {
                    return Err(format!(
                        "group {name:?}: duplicate or out-of-range bit {}",
                        member.bit
                    ));
                }
            }
            for trigger in names("group trigger", &group.triggers)?.keys() {
                if !members.contains(trigger) {
                    return Err(format!(
                        "group {name:?}: trigger {trigger:?} is not a member"
                    ));
                }
                budget.charge(group.members.len())?;
                affected.entry(index[*trigger]).or_default().push(group);
            }
        }

        for (i, groups) in affected {
            let site = &mut sites[i];
            let params: HashSet<_> = site.params.iter().flatten().map(|w| w >> 1).collect();
            let mut owners: HashMap<_, _> = site
                .writes
                .iter()
                .map(|&w| (w >> 1, (w & 1 != 0, site.name.as_str())))
                .collect();
            for group in groups {
                for member in &group.members {
                    let bit = member.bit;
                    if params.contains(&bit) {
                        return Err(format!(
                            "group {:?} aliases parameter bit {bit} of site {:?}",
                            group.name, site.name
                        ));
                    }
                    if let Some(&(old, owner)) = owners.get(&bit) {
                        if old != member.value {
                            return Err(format!("site {:?}: conflicting writes at bit {bit} from {owner:?} and group {:?}", site.name, group.name));
                        }
                    } else {
                        owners.insert(bit, (member.value, group.name.as_str()));
                        site.writes.push(2 * bit + u32::from(member.value));
                    }
                }
            }
        }
        Ok(())
    }
}
