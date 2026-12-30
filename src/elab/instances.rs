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
            #[cfg(feature = "named-data")]
            ExprKind::WordArgument(ty) => match ty.as_ref() {
                syntax::Type::Bit => f.write_str("bit"),
                syntax::Type::Sint(n) => write!(f, "sint[{n}]"),
                syntax::Type::Uint(n) => write!(f, "uint[{n}]"),
                _ => Err(fmt::Error),
            },
            ExprKind::PackedWidth(ty) => match ty.as_ref() {
                syntax::Type::Bit => f.write_str("$packed_width(bit)"),
                syntax::Type::Sint(n) => write!(f, "$packed_width(sint[{n}])"),
                syntax::Type::Uint(n) => write!(f, "$packed_width(uint[{n}])"),
                #[cfg(feature = "named-data")]
                syntax::Type::Named(t) => write!(f, "$packed_width({})", t.text),
                syntax::Type::Clock | syntax::Type::Reset => Err(fmt::Error),
            },
            ExprKind::Not(e) => write!(f, "!({e})"),
            ExprKind::Mux(c, y, n) => write!(f, "({c} ? {y} : {n})"),
            #[cfg(all(feature = "pure-functions", feature = "named-data"))]
            ExprKind::GenericCall(call) => {
                write!(f, "{}[", call.name)?;
                for (i, (key, ty)) in call.types.iter().enumerate() {
                    if i > 0 {
                        f.write_str(", ")?;
                    }
                    write!(f, "{} = ", key.text)?;
                    match ty {
                        syntax::Type::Named(t) => f.write_str(&t.text)?,
                        syntax::Type::Bit => f.write_str("bit")?,
                        syntax::Type::Sint(n) => write!(f, "sint[{n}]")?,
                        syntax::Type::Uint(n) => write!(f, "uint[{n}]")?,
                        _ => return Err(fmt::Error),
                    }
                }
                f.write_str("](")?;
                for (i, arg) in call.args.iter().enumerate() {
                    if i > 0 {
                        f.write_str(", ")?;
                    }
                    write!(f, "{arg}")?;
                }
                f.write_str(")")
            }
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
                    if matches!(e.kind, ExprKind::Binary(..)) && super::expr::natural_operator(op) {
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

#[derive(Default)]
pub(super) struct Bindings {
    pub(super) domains: BTreeMap<String, String>,
    controls: BTreeMap<String, String>,
}

pub(super) fn compare(op: &str, left: &BigUint, right: &BigUint) -> bool {
    match op {
        "==" => left == right,
        "!=" => left != right,
        "<" => left < right,
        "<=" => left <= right,
        ">" => left > right,
        ">=" => left >= right,
        _ => false,
    }
}

impl Builder {
    // Check every clause, including those following an already matching
    // alternative. A miss is advisory. A malformed declaration is an error.
    pub(super) fn covered(&self, module: &Module) -> Result<bool> {
        let mut covered = false;
        for group in &module.verified {
            let mut matches = true;
            for expr in group {
                let ExprKind::Binary(op, lhs, rhs) = &expr.kind else {
                    return Err(Error::new(
                        expr.at,
                        "E_VERIFIED",
                        "expected a parameter comparison",
                    ));
                };
                let ExprKind::Ref(name) = &lhs.kind else {
                    return Err(Error::new(
                        lhs.at,
                        "E_VERIFIED",
                        "expected a declared module parameter",
                    ));
                };
                if let Some(&value) = self.design.bool_parameters.get(name) {
                    let expected = match &rhs.kind {
                        ExprKind::Ref(s) if s == "true" => true,
                        ExprKind::Ref(s) if s == "false" => false,
                        _ => {
                            return Err(Error::new(
                                rhs.at,
                                "E_VERIFIED",
                                "expected true or false for bool parameter",
                            ))
                        }
                    };
                    matches &= match op.as_str() {
                        "==" => value == expected,
                        "!=" => value != expected,
                        _ => {
                            return Err(Error::new(
                                expr.at,
                                "E_VERIFIED",
                                "bool only supports == and !=",
                            ))
                        }
                    };
                    continue;
                }
                if !matches!(rhs.kind, ExprKind::Number(_)) {
                    return Err(Error::new(
                        rhs.at,
                        "E_VERIFIED",
                        "expected a natural number for numeric parameter",
                    ));
                }
                let left = self.design.parameters.get(name).ok_or_else(|| {
                    Error::new(
                        lhs.at,
                        "E_VERIFIED",
                        format!("expected a declared module parameter, got {lhs}"),
                    )
                })?;
                let right = self.natural(rhs)?;
                matches &= compare(op, left, &right);
            }
            covered |= matches;
        }
        Ok(covered)
    }

    pub(super) fn constraint(&mut self, e: &Expr) -> Result<()> {
        let fail =
            |message: String| Error::new(e.at, "E_CONSTRAINT", format!("{e} failed ({message})"));
        let ExprKind::Binary(op, a, b) = &e.kind else {
            return Err(fail("expected comparison".into()));
        };
        let context = |error: Error| {
            if error.code == "E_LIMIT" {
                return error;
            }
            let mut diagnostic = fail(error.message);
            // A called function can fail on a different line from the guard.
            if self.program.is_some() {
                diagnostic.at = error.at;
                diagnostic = diagnostic.related(&self.design.source, e.at);
            }
            diagnostic
        };
        if self.is_condition(a) || self.is_condition(b) {
            return if self.static_condition(e).map_err(context)? {
                Ok(())
            } else {
                Err(fail("false".into()))
            };
        }
        let left = self.natural(a).map_err(context)?;
        let right = self.natural(b).map_err(context)?;
        let ok = compare(op, &left, &right);
        if ok {
            Ok(())
        } else {
            Err(fail(format!("{left} {op} {right}")))
        }
    }

    pub(crate) fn arguments(&mut self, call: &Call) -> Result<Arguments> {
        let mut args = Arguments::default();
        let values = &mut args.values;
        for (param, expr) in &call.params {
            #[cfg(feature = "named-data")]
            let duplicate_type = args
                .payloads
                .as_ref()
                .is_some_and(|types| types.contains_key(&param.text));
            #[cfg(not(feature = "named-data"))]
            let duplicate_type = false;
            if duplicate_type || values.contains_key(&param.text) {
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
                error.context_mut().parameters = Some(args.values);
                return Err(error);
            }
            #[cfg(feature = "named-data")]
            if let Some(layout) = self.payload_argument(expr)? {
                args.payloads
                    .get_or_insert_with(Default::default)
                    .insert(param.text.clone(), layout);
                continue;
            }
            let value = if self.is_condition(expr) {
                self.static_condition(expr).map(Parameter::Bool)
            } else {
                self.natural(expr).map(Parameter::Natural)
            }
            .map_err(|e| {
                let mut error = Error::new(
                    e.at,
                    if e.code == "E_LIMIT" {
                        "E_LIMIT"
                    } else {
                        "E_CONST"
                    },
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
        Ok(args)
    }

    // Data ownership comes from the connected domain of each formal pin,
    // never from the spelling of a domain or declaration order. A single
    // clocked child still has to match the surrounding sync block.
    fn controls(&self, child: &Design, call: &Call, owner: Option<&str>) -> Result<Bindings> {
        // A root asynchronous input may feed its local synchronizer.
        // No raw input may cross a module boundary.
        if child
            .signals
            .iter()
            .any(|s| s.domain.as_deref() == Some("async"))
        {
            return Err(Error::new(
                call.name.at,
                "E_DOMAIN",
                format!(
                    "{}: asynchronous inputs must be synchronized before entering a child",
                    child.module
                ),
            ));
        }
        for d in [&self.design, child] {
            if d.latch.is_some() || d.domains.values().any(|domain| domain.edge == Edge::Both) {
                return Err(Error::new(
                    call.name.at,
                    "E_DOMAIN",
                    format!("{}: hierarchy requires single-edge domains", d.module),
                ));
            }
        }
        let mut binding = Bindings::default();
        let name = &call.name.text;
        let explicit = child.domains.len() > 1;
        let argument = |pin: &str| {
            call.inputs
                .iter()
                .find(|(p, _)| p.text == pin)
                .map(|(_, e)| e)
        };
        let direct = |pin: &str| {
            argument(pin).and_then(|expr| match &expr.kind {
                ExprKind::Ref(s) => Some(s.as_str()),
                _ => None,
            })
        };
        let mut claimed = BTreeMap::new();
        for (local, domain) in &child.domains {
            let mismatch = |pin: &str, code, message| {
                let at = argument(pin).map_or(call.name.at, |expr| expr.at);
                Error::new(at, code, message).related(&child.source, domain.at)
            };
            let clock = &domain.clock;
            if explicit && argument(clock).is_none() {
                return Err(mismatch(
                    clock,
                    "E_PORT",
                    format!("{name} missing input {clock}"),
                ));
            }
            let mut candidates = self
                .design
                .domains
                .iter()
                .filter(|(key, parent)| {
                    parent.edge == domain.edge
                        && if explicit {
                            direct(clock) == Some(&parent.clock)
                        } else {
                            owner == Some(key.as_str())
                        }
                })
                .peekable();
            if candidates.peek().is_none() {
                return Err(mismatch(
                    clock,
                    "E_CLOCK",
                    format!(
                        "{name}.{clock} requires a {:?} edge of a matching enclosing clock",
                        domain.edge
                    ),
                ));
            }
            let pin = domain.reset.as_deref().unwrap_or(clock);
            let mut compatible = candidates.filter(|(_, parent)| {
                parent.reset.is_some() == domain.reset.is_some()
                    && parent.active_high == domain.active_high
                    && parent.mode == domain.mode
                    && (!explicit
                        || domain.reset.is_none()
                        || direct(pin) == parent.reset.as_deref())
            });
            let Some((parent_name, parent)) = compatible.next() else {
                return Err(mismatch(
                    pin,
                    "E_RESET",
                    format!(
                        "{name}.{pin} requires reset {} on its enclosing domain",
                        reset_name(domain)
                    ),
                ));
            };
            if compatible.next().is_some()
                || binding.domains.values().any(|mapped| mapped == parent_name)
            {
                return Err(mismatch(
                    clock,
                    "E_DOMAIN",
                    format!("ambiguous or repeated domain for {name}.{local}"),
                ));
            }
            if claimed
                .insert(&parent.clock, clock)
                .is_some_and(|old| old != clock)
            {
                return Err(mismatch(
                    clock,
                    "E_CLOCK",
                    format!("{name}: different clock inputs must remain distinct"),
                ));
            }
            binding.domains.insert(local.clone(), parent_name.clone());
            binding.controls.insert(clock.clone(), parent.clock.clone());
            if let (Some(formal), Some(actual)) = (&domain.reset, &parent.reset) {
                binding.controls.insert(formal.clone(), actual.clone());
            }
        }
        if explicit && !binding.domains.values().any(|k| Some(k.as_str()) == owner) {
            return Err(Error::new(
                call.name.at,
                "E_DOMAIN",
                format!("{name} must connect to its enclosing sync domain"),
            ));
        }
        Ok(binding)
    }

    // Resolve multiclock sites once, before lowering connect. Group links can
    // add data arguments, but never affect a clock or reset binding.
    pub(crate) fn bind_domains(
        &mut self,
        module: &Module,
        path: &str,
        children: &BTreeMap<String, (&str, &Design)>,
    ) -> Result<()> {
        if !children.values().any(|(_, d)| d.domains.len() > 1) {
            return Ok(());
        }
        for block in &module.blocks {
            for item in &block.bindings {
                let Binding::Instance(call) = item else {
                    continue;
                };
                let name = &call.name.text;
                let child = children[name].1;
                if child.domains.len() > 1 {
                    let owner = block.domain.as_ref().map(|d| d.text.as_str());
                    let bindings = self.controls(child, call, owner).map_err(|e| {
                        e.in_instance(&format!("{path}.{name}"), &child.parameter_values())
                    })?;
                    self.multi.insert(name.clone(), bindings);
                }
            }
        }
        Ok(())
    }

    // All child outputs are visible before checking any call's arguments.
    // This permits, e.g., ready flowing from a later consumer into a FIFO
    // whose valid flows in the opposite direction. Pin-level cycle checks
    // still run after all actual arguments and wires have been typed.
    pub(super) fn prepare_instances(
        &mut self,
        module: &Module,
        children: &BTreeMap<String, (&str, &Design)>,
    ) -> Result<()> {
        for block in &module.blocks {
            let owner = block.domain.as_ref().map(|d| d.text.clone());
            for item in &block.bindings {
                let Binding::Instance(call) = item else {
                    continue;
                };
                let Some((_, child)) = children.get(&call.name.text) else {
                    continue;
                };
                self.owner = owner.clone();
                self.declare(&call.name)?;
                for out in &child.signals {
                    if matches!(out.role, Role::Output { .. }) {
                        let name = Name {
                            text: format!("{}.{}", call.name.text, out.name),
                            at: call.name.at,
                        };
                        if child.domains.len() > 1 {
                            let binding = &self.multi[&call.name.text];
                            self.owner = out.domain.as_ref().map(|k| binding.domains[k].clone());
                        }
                        #[cfg(feature = "named-data")]
                        if let Some(layout) =
                            self.port_layout(Some(&call.name.text), child, &out.name)
                        {
                            self.design
                                .layouts
                                .insert(name.text.clone(), layout.clone());
                        }
                        self.signal(&name, out.ty, Role::InstanceOutput)?;
                        #[cfg(feature = "interfaces")]
                        if let Some(pin) = child.interface_pins.get(&out.name) {
                            self.rename_pin(&name.text, format!("{}.{}", call.name.text, pin.path));
                        }
                    }
                }
            }
        }
        Ok(())
    }

    pub(super) fn bind_instance(
        &mut self,
        call: &Call,
        symbol: &str,
        child: &Design,
    ) -> Result<()> {
        let name = &call.name.text;
        let at = call.name.at;
        let Bindings { controls, domains } = if child.domains.len() > 1 {
            self.multi.remove(name).expect("bound multiclock instance")
        } else {
            self.controls(child, call, self.owner.as_deref())?
        };
        let mut ports: BTreeMap<_, _> = child
            .signals
            .iter()
            .filter(|s| matches!(s.role, Role::Input))
            .map(|s| (child.port_path(&s.name), s))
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
                let owner = self.owner.clone();
                if let Some(domain) = &port.domain {
                    self.owner = Some(domains[domain].clone());
                }
                #[cfg(feature = "named-data")]
                let input = match self
                    .port_layout(Some(&call.name.text), child, &port.name)
                    .cloned()
                {
                    Some(layout) => self.packed_operand(expr, &layout),
                    None => self.operand(expr, port.ty),
                };
                #[cfg(not(feature = "named-data"))]
                let input = self.operand(expr, port.ty);
                let input = input.map_err(|mut e| {
                    e.message.push_str(&format!(
                        " for {name}.{p} at {}:{}:{}",
                        child.source, port.at.line, port.at.column
                    ));
                    e.related(&child.source, port.at)
                });
                self.owner = owner;
                inputs.insert(port.name.clone(), input?);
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
            domains,
            inputs,
            outputs,
            node_start: self.design.nodes.len(),
        });
        Ok(())
    }
}
