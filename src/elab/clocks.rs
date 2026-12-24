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
        if m.named {
            return Err(Error::new(
                m.name.at,
                "E_TARGET",
                "named domains not supported",
            ));
        }
        for domain in &m.domains {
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
            self.control(&reset.signal, &[Type::Bit, Type::Reset])?;
            let name = domain.name.text.clone();
            for s in &mut self.design.signals {
                if matches!(s.ty, Type::Bit | Type::Uint(_)) && s.name != reset.signal.text {
                    s.domain = Some(name.clone());
                }
            }
            self.design.domains.insert(
                name,
                Domain {
                    at: domain.edge.at,
                    clock: domain.clock.text.clone(),
                    rising: domain.edge.text == "rising",
                    reset: reset.signal.text.clone(),
                    active_high: reset.active_high,
                    mode: ResetMode::Sync,
                },
            );
        }
        Ok(())
    }
}
