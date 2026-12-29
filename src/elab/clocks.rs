use super::*;
use crate::ir::{Domain, Edge, Latch, ResetMode};

impl Builder {
    fn control(&self, name: &Name, types: &[Type]) -> Result<()> {
        if let Some(&i) = self.index.get(&name.text) {
            let s = &self.design.signals[i];
            #[cfg(feature = "named-data")]
            if self.design.layouts.contains_key(&s.name) {
                return Err(Error::new(
                    name.at,
                    "E_CLOCK",
                    format!("{} is data, not a control input", name.text),
                ));
            }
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

    fn domain(&self, d: &syntax::Domain, named: bool) -> Result<Domain> {
        self.control(&d.clock, &[Type::Clock])?;
        let edge = match d.edge.text.as_str() {
            "rising" => Edge::Rising,
            "falling" => Edge::Falling,
            "both" => Edge::Both,
            _ => unreachable!("parser checks edges"),
        };
        if let Some(reset) = &d.reset {
            self.control(
                &reset.signal,
                if named {
                    &[Type::Reset]
                } else {
                    &[Type::Bit, Type::Reset]
                },
            )?;
            if edge == Edge::Both && reset.mode != ResetMode::Sync {
                return Err(Error::new(
                    d.edge.at,
                    "E_RESET",
                    "asynchronous reset requires one active edge",
                ));
            }
            for old in self
                .design
                .domains
                .values()
                .filter(|old| old.reset.as_ref() == Some(&reset.signal.text))
            {
                if reset.mode != ResetMode::AsyncSync
                    || old.mode != ResetMode::AsyncSync
                    || old.active_high != reset.active_high
                    || (old.clock == d.clock.text && old.edge == edge)
                {
                    return Err(Error::new(
                        reset.signal.at,
                        "E_RESET",
                        format!("incompatible sharing of reset {}", reset.signal.text),
                    ));
                }
            }
        }
        let reset = d.reset.as_ref();
        Ok(Domain {
            at: d.edge.at,
            clock: d.clock.text.clone(),
            edge,
            reset: reset.map(|r| r.signal.text.clone()),
            active_high: reset.is_some_and(|r| r.active_high),
            mode: reset.map_or(ResetMode::Sync, |r| r.mode),
        })
    }

    pub(super) fn clocks(&mut self, m: &Module) -> Result<()> {
        if !m.named {
            if let Some(extra) = self
                .design
                .signals
                .iter()
                .filter(|s| s.ty == Type::Clock)
                .nth(1)
            {
                return Err(Error::new(
                    extra.at,
                    "E_DOMAIN",
                    "multiple clock inputs require named domains",
                ));
            }
        }
        if let Some(latch) = &m.latch {
            self.control(&latch.gate, &[Type::Bit, Type::Clock])?;
            self.design.latch = Some(Latch {
                gate: latch.gate.text.clone(),
                high: latch.high,
                at: latch.at,
            });
        }
        for domain in &m.domains {
            if m.named {
                self.declare(&domain.name)?;
            }
            let checked = self.domain(domain, m.named)?;
            self.design
                .domains
                .insert(domain.name.text.clone(), checked);
        }

        for port in &m.ports {
            let index = self.index[self.design.port_path(&port.name.text)];
            let s = &mut self.design.signals[index];
            if !matches!(s.ty, Type::Bit | Type::Uint(_) | Type::Sint(_)) {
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
                if default.reset.as_ref() != Some(&s.name) {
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
        self.check_domain(&s.name, s.domain.as_deref(), at)
    }

    pub(super) fn check_domain(&self, name: &str, domain: Option<&str>, at: Span) -> Result<()> {
        if let Some(owner) = domain {
            let current = self.owner.as_deref().unwrap_or("outside sync");
            if current != owner {
                return Err(Error::new(
                    at,
                    "E_CDC",
                    format!("{name} belongs to {owner}, accessed from {current}"),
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
                let destination = self.owner.as_ref().expect("sync block");
                if self.design.domains[destination].edge == Edge::Both {
                    return Err(Error::new(
                        name.at,
                        "E_CDC",
                        format!("sync_level requires one destination edge in {destination}"),
                    ));
                }
                let valid = self.index.get(&source.text).is_some_and(|&i| {
                    let s = &self.design.signals[i];
                    #[cfg(feature = "named-data")]
                    if self.design.layouts.contains_key(&s.name) {
                        return false;
                    }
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
