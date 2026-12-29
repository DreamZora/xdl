//! A reset arrival window describes one synchronous input, never a clock
//! exception or a recovery/removal check. Count logical loads before mapping.
use super::{bind::in_file, TimingIr};
use crate::ir::{Design, Domain, Edge, ResetMode, Role};
use crate::project::Build;
use crate::syntax::IoSpec;
use crate::{Error, Result};
use std::collections::BTreeMap;

#[derive(Debug)]
pub struct ResetLoad {
    pub active_high: bool,
    pub register_bits: usize,
    /// Clocked read and/or write control. A reset never clears the array.
    pub clocked_memories: usize,
}

pub(super) fn resolve(
    design: &Design,
    spec: &IoSpec,
    control: Option<&Domain>,
) -> Result<ResetLoad> {
    let port = &spec.port.text;
    let domain = control.ok_or_else(|| {
        Error::new(
            spec.port.at,
            "E_TIMING_TARGET",
            format!(
                "expected a synchronous reset input, got {}.{port}",
                design.module
            ),
        )
    })?;
    let error =
        |at, message| Error::new(at, "E_TIMING_TARGET", message).related(&design.source, domain.at);
    if domain.mode != ResetMode::Sync {
        return Err(error(
            spec.port.at,
            format!("{port}: asynchronous assertion requires separate recovery/removal checks"),
        ));
    }
    let edge = match domain.edge {
        Edge::Rising => "rising",
        Edge::Falling => "falling",
        Edge::Both => {
            return Err(error(
                spec.port.at,
                format!("{port}: a reset budget requires a single active clock edge"),
            ))
        }
    };
    if spec.clock.text != domain.clock || spec.rising != (domain.edge == Edge::Rising) {
        return Err(error(
            spec.clock.at,
            format!(
                "{port}: expected reset budget relative to {edge}({})",
                domain.clock
            ),
        ));
    }
    Ok(ResetLoad {
        active_high: domain.active_high,
        register_bits: 0,
        clocked_memories: 0,
    })
}

// None marks an overflow local to this pin. Keep propagating other pins:
// only top-level ports with an actual budget require representable totals.
#[derive(Copy, Clone)]
struct Loads {
    bits: Option<usize>,
    memories: Option<usize>,
}

impl Default for Loads {
    fn default() -> Self {
        Self {
            bits: Some(0),
            memories: Some(0),
        }
    }
}

impl Loads {
    fn add(&mut self, other: Self) {
        self.bits = self.bits.and_then(|n| n.checked_add(other.bits?));
        self.memories = self.memories.and_then(|n| n.checked_add(other.memories?));
    }
}

type Counts<'a> = BTreeMap<&'a str, Loads>;

// Each checked control connection preserves reset mode, polarity and edge.
// Reuse a definition's summary but add each actual instance once.
fn count<'a>(design: &'a Design, children: &BTreeMap<&str, Counts<'a>>) -> Counts<'a> {
    let mut counts = Counts::new();
    for signal in &design.signals {
        let bits = match signal.role {
            Role::Reg { reset: Some(_), .. } => Some(signal.ty.width()),
            Role::SyncLevel { .. } => signal.ty.width().checked_mul(2),
            _ => continue,
        };
        let domain = &design.domains[signal.domain.as_ref().expect("state domain")];
        if let Some(pin) = &domain.reset {
            counts.entry(pin).or_default().add(Loads {
                bits,
                ..Loads::default()
            });
        }
    }
    for memory in &design.memories {
        let reader = (memory.read.mode == crate::ir::ReadMode::Disjoint
            && memory.read.domain != memory.domain)
            .then_some(&memory.read.domain);
        let owner = memory.clocked().then_some(&memory.domain);
        for domain in owner.into_iter().chain(reader) {
            if let Some(pin) = &design.domains[domain].reset {
                counts.entry(pin).or_default().add(Loads {
                    memories: Some(1),
                    ..Loads::default()
                });
            }
        }
    }
    for call in &design.instances {
        for (&pin, loads) in &children[call.definition.as_str()] {
            counts.entry(&call.controls[pin]).or_default().add(*loads);
        }
    }
    counts
}

pub(super) fn check_loads(ir: &mut TimingIr, top: &Design, build: Option<&Build>) -> Result<()> {
    if !ir.io.values().any(|io| io.reset.is_some()) {
        return Ok(());
    }
    // In a project this runs after the existing instance and path limits.
    let mut children = BTreeMap::new();
    if let Some(build) = build {
        for key in &build.order {
            if key != &build.top {
                let local = count(&build.definitions[key].design, &children);
                children.insert(key.as_str(), local);
            }
        }
    }
    let counts = count(top, &children);
    for (pin, budget) in &mut ir.io {
        let Some(load) = &mut budget.reset else {
            continue;
        };
        let Some(counts) = counts.get(pin.as_str()) else {
            let origin = &budget.sources[0];
            return Err(in_file(
                Error::new(
                    origin.at,
                    "E_TIMING_TARGET",
                    format!(
                        "{}.{}: no state or clocked memory consumes this reset",
                        top.module, pin
                    ),
                ),
                &origin.file,
            ));
        };
        let Some((bits, memories)) = counts.bits.zip(counts.memories) else {
            let origin = &budget.sources[0];
            return Err(in_file(
                Error::new(
                    origin.at,
                    "E_LIMIT",
                    format!(
                        "{}.{}: reset load count exceeds {}",
                        top.module,
                        pin,
                        usize::MAX
                    ),
                ),
                &origin.file,
            ));
        };
        load.register_bits = bits;
        load.clocked_memories = memories;
    }
    Ok(())
}
