//! Count repeated instances without constructing bindings that a path limit
//! will discard. A subtree summary is relative to the caller's path.
use super::{in_file, Build, Design, Error, Instance, Result, LIMIT, NAME_BYTES};
use std::collections::BTreeMap;

#[derive(Clone, Copy, Default)]
pub(super) struct Paths {
    count: usize,
    bytes: usize,
}

impl Paths {
    // A call adds itself and all descendants. Every path in that group
    // starts with the same prefix, including the call's name.
    fn including(self, prefix: usize, descendants: Self) -> Self {
        let count = descendants.count.saturating_add(1);
        Self {
            count: self.count.saturating_add(count),
            bytes: self
                .bytes
                .saturating_add(descendants.bytes)
                .saturating_add(prefix.saturating_mul(count)),
        }
    }

    fn fits(self) -> bool {
        self.count <= LIMIT && self.bytes <= NAME_BYTES
    }

    pub(super) fn visit(
        &mut self,
        build: &Build,
        parent: &Design,
        path: &str,
        call: &Instance,
    ) -> Result<()> {
        *self = self.including(path.len() + 1 + call.name.len(), Self::default());
        if self.fits() {
            return Ok(());
        }
        let child = &build.definitions[&call.definition].design;
        let child_path = format!("{path}.{}", call.name);
        Err(in_file(
            Error::new(
                call.at,
                "E_LIMIT",
                format!(
                    "timing expansion exceeds {LIMIT} instance paths or 16 MiB of path names at {child_path} ({} paths, {} bytes)",
                    self.count, self.bytes
                ),
            ).in_instance(&child_path, &child.parameter_values()),
            &parent.source,
        ))
    }
}

/// Only top-level external files are present. A child check can fail before
/// either path limit. So can a pin limit if one site contributes multiple
/// pins. Leave those cases entirely to the normal declaration-order walk.
pub(super) fn preflight(build: &Build) -> Result<()> {
    // Bound scratch space even if an input has more distinct definitions
    // than the ordinary walker would ever reach.
    if build.order.len() > LIMIT {
        return Ok(());
    }
    let mut summaries = BTreeMap::new();
    for symbol in &build.order {
        if symbol == &build.top {
            continue;
        }
        let d = &build.definitions[symbol].design;
        if d.domains.len() > 1 || !build.module(symbol).timing.is_empty() {
            return Ok(());
        }
        // Definitions are ordered after their dependencies. Saturation
        // can only mark an oversized subtree for closer inspection.
        let mut cost = Paths::default();
        for call in &d.instances {
            cost = cost.including(1 + call.name.len(), summaries[&call.definition]);
        }
        summaries.insert(symbol, cost);
    }

    let mut used = Paths::default();
    let mut path = build.top.clone();
    let mut parent = &build.root().design;
    // Skip only whole subtrees that fit. Descend iteratively through
    // the first overflowing child until the exact offending call is found.
    'descend: loop {
        for call in &parent.instances {
            let prefix = path.len() + 1 + call.name.len();
            let through = used.including(prefix, summaries[&call.definition]);
            if through.fits() {
                used = through;
                continue;
            }
            used.visit(build, parent, &path, call)?;
            path.push('.');
            path.push_str(&call.name);
            parent = &build.definitions[&call.definition].design;
            continue 'descend;
        }
        return Ok(());
    }
}
