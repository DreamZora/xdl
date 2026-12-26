//! Check the caller's constants first. Connect hardware only after the callee
//! has a checked interface for those exact parameters.
use super::*;
use crate::ir::{Domain, Edge, Instance, ResetMode};
use crate::syntax::{ExprKind, Instance as Call};
use std::fmt;

impl fmt::Display for Expr {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match &self.kind {
            ExprKind::Number(s) | ExprKind::Ref(s) => f.write_str(s),
            ExprKind::Not(e) => write!(f, "!({e})"),
            ExprKind::Mux(c, y, n) => write!(f, "({c} ? {y} : {n})"),
            ExprKind::Call(name, args) => {
                write!(f, "{name}(")?;
                for (i, arg) in args.iter().enumerate() {
                    if i > 0 {
                        f.write_str(", ")?;
                    }
                    write!(f, "{arg}")?;
                }
                f.write_str(")")
            }
            ExprKind::Binary(op, a, b) => {
                let operand = |e: &Expr| {
                    if matches!(e.kind, ExprKind::Binary(..))
                        && matches!(op.as_str(), "+" | "-" | "*")
                    {
                        format!("({e})")
                    } else {
                        e.to_string()
                    }
                };
                write!(f, "{} {op} {}", operand(a), operand(b))
            }
        }
    }
}

fn reset_name(domain: &Domain) -> String {
    let Some(pin) = &domain.reset else {
        return "none".into();
    };
    let mode = match domain.mode {
        ResetMode::Sync => "sync",
        ResetMode::Async => "async",
        ResetMode::AsyncSync => "async_sync",
    };
    let active = if domain.active_high { "high" } else { "low" };
    format!("{mode} {active}({pin})")
}

impl Builder {
    pub(super) fn constraint(&mut self, e: &Expr) -> Result<()> {
        let fail =
            |message: String| Error::new(e.at, "E_CONSTRAINT", format!("{e} failed ({message})"));
        let ExprKind::Binary(op, a, b) = &e.kind else {
            return Err(fail("expected comparison".into()));
        };
        let left = self.natural(a).map_err(|e| fail(e.message))?;
        let right = self.natural(b).map_err(|e| fail(e.message))?;
        let ok = match op.as_str() {
            "==" => left == right,
            "!=" => left != right,
            "<" => left < right,
            "<=" => left <= right,
            ">" => left > right,
            ">=" => left >= right,
            _ => false,
        };
        if ok {
            Ok(())
        } else {
            Err(fail(format!("{left} {op} {right}")))
        }
    }

    pub(crate) fn arguments(&mut self, call: &Call) -> Result<BTreeMap<String, BigUint>> {
        let mut values = BTreeMap::new();
        for (param, expr) in &call.params {
            if values.contains_key(&param.text) {
                let previous = call
                    .params
                    .iter()
                    .find(|(p, _)| p.text == param.text)
                    .unwrap();
                let mut error = Error::new(
                    param.at,
                    "E_DUP",
                    format!("duplicate parameter {}", param.text),
                )
                .related(&self.design.source, previous.0.at);
                error.context_mut().parameters = Some(values);
                return Err(error);
            }
            let value = self.natural(expr).map_err(|e| {
                let mut error = Error::new(
                    expr.at,
                    "E_CONST",
                    format!(
                        "{}.{} requires an elaboration constant: {}",
                        call.name.text, param.text, e.message
                    ),
                );
                error.context_mut().parameters = Some(values.clone());
                error
            })?;
            values.insert(param.text.clone(), value);
        }
        Ok(values)
    }

    fn controls(&self, child: &Design, call: &Call) -> Result<BTreeMap<String, String>> {
        let mut pins = BTreeMap::new();
        // Flattening shares one clock history. Direct async reset can use that
        // same history, but a release synchronizer has its own state.
        for d in [&self.design, child] {
            if d.latch.is_some()
                || d.domains.len() > 1
                || d.domains
                    .values()
                    .any(|domain| domain.edge == Edge::Both || domain.mode == ResetMode::AsyncSync)
                || d.signals
                    .iter()
                    .any(|s| s.domain.as_deref() == Some("async"))
            {
                return Err(Error::new(
                    call.name.at,
                    "E_DOMAIN",
                    format!(
                        "{}: hierarchy requires combinational logic or one single-edge domain \
                         without async_sync or @async inputs",
                        d.module
                    ),
                ));
            }
        }
        if let Some(domain) = child.domains.values().next() {
            let name = &call.name.text;
            let mismatch = |pin: &str, code, message| {
                let at = call
                    .inputs
                    .iter()
                    .find(|(p, _)| p.text == pin)
                    .map_or(call.name.at, |(_, expr)| expr.at);
                Error::new(at, code, message).related(&child.source, domain.at)
            };
            let parent = self.owner.as_ref().and_then(|k| self.design.domains.get(k));
            let Some(parent) = parent.filter(|d| d.edge == domain.edge) else {
                let actual = parent.map_or_else(
                    || "no clock".into(),
                    |d| format!("{:?}({})", d.edge, d.clock),
                );
                return Err(mismatch(
                    &domain.clock,
                    "E_CLOCK",
                    format!(
                        "{name}.{} requires a {:?} edge, enclosing domain has {actual}",
                        domain.clock, domain.edge
                    ),
                ));
            };
            if parent.reset.is_some() != domain.reset.is_some()
                || parent.active_high != domain.active_high
                || parent.mode != domain.mode
            {
                let pin = domain.reset.as_deref().unwrap_or(&domain.clock);
                return Err(mismatch(
                    pin,
                    "E_RESET",
                    format!(
                        "{name}.{pin} requires reset {}, enclosing domain has reset {}",
                        reset_name(domain),
                        reset_name(parent)
                    ),
                ));
            }
            pins.insert(domain.clock.clone(), parent.clock.clone());
            if let (Some(formal), Some(actual)) = (&domain.reset, &parent.reset) {
                pins.insert(formal.clone(), actual.clone());
            }
        }
        Ok(pins)
    }

    pub(super) fn bind_instance(
        &mut self,
        call: &Call,
        symbol: &str,
        child: &Design,
    ) -> Result<()> {
        let name = &call.name.text;
        let at = call.name.at;
        let controls = self.controls(child, call)?;
        let mut ports: BTreeMap<_, _> = child
            .signals
            .iter()
            .filter(|s| matches!(s.role, Role::Input))
            .map(|s| (s.name.as_str(), s))
            .collect();
        let mut inputs = BTreeMap::new();
        let mut seen = BTreeMap::new();
        for (pin, expr) in &call.inputs {
            let p = pin.text.as_str();
            if let Some(previous) = seen.insert(p, pin.at) {
                return Err(
                    Error::new(pin.at, "E_DUP", format!("duplicate binding {name}.{p}"))
                        .related(&self.design.source, previous),
                );
            }
            let port = ports.remove(p).ok_or_else(|| {
                Error::new(pin.at, "E_PORT", format!("{symbol} has no input {p}"))
            })?;
            if let Some(required) = controls.get(p) {
                if !matches!(&expr.kind,ExprKind::Ref(s) if s==required) {
                    let code = if port.ty == Type::Clock {
                        "E_CLOCK"
                    } else {
                        "E_RESET"
                    };
                    return Err(Error::new(
                        expr.at,
                        code,
                        format!("{name}.{p} must bind directly to {required}, got {expr}"),
                    )
                    .related(&child.source, port.at));
                }
            } else {
                if matches!(port.ty, Type::Clock | Type::Reset) {
                    return Err(Error::new(
                        pin.at,
                        "E_DOMAIN",
                        format!("unbound control {name}.{p}"),
                    ));
                }
                let input = self
                    .expr(expr, Some(port.ty))
                    .and_then(|v| self.fit(v, port.ty, expr.at))
                    .map_err(|mut e| {
                        e.message.push_str(&format!(
                            " for {name}.{p} at {}:{}:{}",
                            child.source, port.at.line, port.at.column
                        ));
                        e.related(&child.source, port.at)
                    })?;
                inputs.insert(pin.text.clone(), input);
            }
        }
        if let Some(port) = ports.values().next() {
            return Err(Error::new(
                at,
                "E_PORT",
                format!("{name} missing inputs {:?}", ports.keys()),
            )
            .related(&child.source, port.at));
        }
        let mut outputs = BTreeMap::new();
        for out in &child.signals {
            if matches!(out.role, Role::Output { .. }) {
                let text = format!("{name}.{}", out.name);
                outputs.insert(out.name.clone(), text);
            }
        }
        self.design.instances.push(Instance {
            name: name.clone(),
            at,
            definition: symbol.to_owned(),
            domain: self.owner.clone(),
            controls,
            inputs,
            outputs,
            node_start: self.design.nodes.len(),
        });
        Ok(())
    }
}
