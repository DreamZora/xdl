use super::*;
use crate::ir::{Domain, ResetMode};

impl Builder {
    fn control(&self, name: &Name, types: &[Type]) -> Result<()> {
        if let Some(&i) = self.index.get(&name.text) {
            let s = &self.design.signals[i];
            if matches!(s.role, Role::Input) && types.contains(&s.ty) {
                return Ok(());
            }
        }
        Err(Error::new(
            name.at,
            "E_CLOCK",
            format!("expected {types:?} input, got {}", name.text),
        ))
    }

    pub(super) fn clocks(&mut self, m: &Module) -> Result<()> {
        for domain in &m.domains {
            if m.named {
                self.declare(&domain.name)?;
            }
            if domain.edge.text == "both" {
                return Err(Error::new(
                    domain.edge.at,
                    "E_TARGET",
                    "dual-edge update is unsupported",
                ));
            }
            self.control(&domain.clock, &[Type::Clock])?;
            let reset = domain.reset.as_ref().ok_or_else(|| {
                Error::new(domain.edge.at, "E_TARGET", "reset none is unsupported")
            })?;
            self.control(
                &reset.signal,
                if m.named {
                    &[Type::Reset]
                } else {
                    &[Type::Bit, Type::Reset]
                },
            )?;
            let rising = domain.edge.text == "rising";
            for old in self
                .design
                .domains
                .values()
                .filter(|d| d.reset == reset.signal.text)
            {
                if !reset.async_sync
                    || old.mode != ResetMode::AsyncSync
                    || old.active_high != reset.active_high
                    || (old.clock == domain.clock.text && old.rising == rising)
                {
                    return Err(Error::new(
                        reset.signal.at,
                        "E_RESET",
                        format!("incompatible sharing of reset {}", reset.signal.text),
                    ));
                }
            }
            self.design.domains.insert(
                domain.name.text.clone(),
                Domain {
                    at: domain.edge.at,
                    clock: domain.clock.text.clone(),
                    rising,
                    reset: reset.signal.text.clone(),
                    active_high: reset.active_high,
                    mode: if reset.async_sync {
                        ResetMode::AsyncSync
                    } else {
                        ResetMode::Sync
                    },
                },
            );
        }

        for port in &m.ports {
            let s = &mut self.design.signals[self.index[&port.name.text]];
            if !matches!(s.ty, Type::Bit | Type::Uint(_)) {
                continue;
            }
            if m.named {
                let owner = port.domain.as_ref().ok_or_else(|| {
                    Error::new(
                        port.name.at,
                        "E_DOMAIN",
                        format!("expected a domain on {}", s.name),
                    )
                })?;
                if !(self.design.domains.contains_key(&owner.text)
                    || (owner.text == "async" && port.input && s.ty == Type::Bit))
                {
                    return Err(Error::new(
                        owner.at,
                        "E_DOMAIN",
                        format!("invalid domain @{} for {}", owner.text, s.name),
                    ));
                }
                s.domain = Some(owner.text.clone());
            } else if let Some(default) = self.design.domains.get("default") {
                if s.name != default.reset {
                    s.domain = Some("default".into());
                }
            }
        }

        let mut missing: BTreeSet<_> = self.design.domains.keys().collect();
        for block in &m.blocks {
            if let Some(name) = &block.domain {
                if !missing.remove(&name.text) {
                    return Err(Error::new(
                        name.at,
                        "E_DOMAIN",
                        format!("unknown or repeated sync block {}", name.text),
                    ));
                }
            }
        }
        if !missing.is_empty() {
            return Err(Error::new(
                m.end,
                "E_DOMAIN",
                format!("missing sync blocks for {missing:?}"),
            ));
        }
        Ok(())
    }

    pub(super) fn check_owner(&self, s: &Signal, at: Span) -> Result<()> {
        if let Some(owner) = &s.domain {
            let current = self.owner.as_deref().unwrap_or("outside sync");
            if current != owner {
                return Err(Error::new(
                    at,
                    "E_CDC",
                    format!("{} belongs to {owner}, accessed from {current}", s.name),
                ));
            }
        }
        Ok(())
    }

    // Register declarations are collected first, so reversing sync blocks
    // cannot turn a legal crossing into an unknown identifier.
    pub(super) fn levels(&mut self, m: &Module) -> Result<()> {
        let mut seen = BTreeSet::new();
        for block in &m.blocks {
            self.owner = block.domain.as_ref().map(|d| d.text.clone());
            for (name, source) in &block.levels {
                let valid = self.index.get(&source.text).is_some_and(|&i| {
                    let s = &self.design.signals[i];
                    s.ty == Type::Bit
                        && s.domain != self.owner
                        && (matches!(s.role, Role::Reg { .. })
                            || (matches!(s.role, Role::Input)
                                && s.domain.as_deref() == Some("async")))
                });
                if !valid {
                    return Err(Error::new(
                        source.at,
                        "E_CDC",
                        format!(
                            "expected a foreign bit register or @async bit input, got {}",
                            source.text
                        ),
                    ));
                }
                if !seen.insert((&source.text, self.owner.clone())) {
                    return Err(Error::new(
                        source.at,
                        "E_CDC",
                        format!("reuse the synchronized value of {}", source.text),
                    ));
                }
                self.signal(
                    name,
                    Type::Bit,
                    Role::SyncLevel {
                        source: source.text.clone(),
                        source_at: source.at,
                    },
                )?;
            }
        }
        Ok(())
    }
}
