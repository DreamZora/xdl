//! Carry the callee's symbolic widths into the caller. SV port connections
//! otherwise accept a truncation which Xumi would have rejected.
use super::*;
use crate::syntax::Instance;

// The default instance$pin convention shares a namespace with generated
// xumi$sizeN, xumi$guardN, etc. Keep a user instance named xumi distinct.
pub(super) fn signal(name: &str) -> std::borrow::Cow<'_, str> {
    match name.strip_prefix("xumi.") {
        Some(pin) => format!("xumi$pin${pin}").into(),
        None => ident(name),
    }
}

pub(super) struct Call {
    target: String,
    overrides: Vec<String>,
    inputs: BTreeMap<String, Option<Kind>>,
    outputs: Vec<String>,
}

impl Emitter {
    pub(super) fn instances(
        &mut self,
        build: &Build,
        symbol: &str,
        block: &syntax::Block,
    ) -> Result<BTreeMap<String, Call>> {
        // Declare all return wires first, including those read by an earlier
        // instance. Pin-level cycle checking already ran on the snapshot.
        let children: BTreeMap<_, _> = build.definitions[symbol]
            .design
            .instances
            .iter()
            .map(|i| (i.name.as_str(), i.definition.as_str()))
            .collect();
        let mut sites = BTreeMap::new();
        for binding in &block.bindings {
            let Binding::Instance(instance) = binding else {
                continue;
            };
            let target = children.get(instance.name.text.as_str()).ok_or_else(|| {
                unsupported(instance.name.at, "expected a fixed instance topology")
            })?;
            let child = build.source_module(target);
            let site = self.interface_at(instance, child)?;
            sites.insert(instance.name.text.clone(), site);
        }
        Ok(sites)
    }

    fn interface_at(&mut self, instance: &Instance, child: &Module) -> Result<Call> {
        let mut site = Call {
            target: child.name.text.clone(),
            overrides: Vec::new(),
            inputs: BTreeMap::new(),
            outputs: Vec::new(),
        };
        let mut arguments = BTreeMap::new();
        // Explicit arguments see only caller constants, including when the
        // child declares a formal of the same name.
        for (name, expr) in &instance.params {
            let kind = child
                .params
                .iter()
                .zip(&child.param_kinds)
                .find(|((formal, _), _)| formal.text == name.text)
                .map(|(_, k)| *k)
                .ok_or_else(|| unsupported(name.at, "expected a child value parameter"))?;
            let value = self.value(expr, kind)?;
            site.overrides
                .push(format!(".{}({value})", ident(&name.text)));
            arguments.insert(name.text.as_str(), value);
        }

        // Bind omitted defaults and private sizes in the callee's scope,
        // using the caller's expression interning, never a default IR width.
        let caller = std::mem::take(&mut self.constants);
        let header = self.header.len();
        let checks = self.checks.len();
        for ((name, default), kind) in child.params.iter().zip(&child.param_kinds) {
            let value = match arguments.remove(name.text.as_str()) {
                Some(value) => value,
                None => self.value(default, *kind)?,
            };
            self.constants.insert(name.text.clone(), (*kind, value));
        }
        for (name, expr) in &child.derived {
            let value = self.natural(expr)?;
            self.constants
                .insert(name.text.clone(), (ConstType::Nat, value));
        }
        let at = instance.name.at;
        for port in &child.ports {
            let pin = &port.name.text;
            if matches!(port.ty, Type::Named(_)) {
                return Err(unsupported(
                    at,
                    format!("{}.{pin} needs a packed scalar port", instance.name.text),
                ));
            }
            if matches!(port.ty, Type::Clock | Type::Reset)
                || child
                    .domains
                    .iter()
                    .any(|d| d.reset.as_ref().is_some_and(|r| &r.signal.text == pin))
            {
                site.inputs.insert(pin.clone(), None);
                continue;
            }
            let kind = self.ty(&port.ty)?;
            if port.input {
                site.inputs.insert(pin.clone(), Some(kind));
            } else {
                let wire = format!("{}.{pin}", instance.name.text);
                self.body
                    .push((at, format!("  wire {}{};", kind.range(), signal(&wire))));
                site.outputs
                    .push(format!(".{}({})", ident(pin), signal(&wire)));
                self.signals.insert(wire, kind);
            }
        }
        self.constants = caller;
        // These checks are generated in the parent, at this particular call.
        // The child module carries the original declaration and its own guards.
        for (origin, _) in &mut self.header[header..] {
            *origin = at;
        }
        for check in &mut self.checks[checks..] {
            check.at = at;
        }
        Ok(site)
    }

    pub(super) fn connect_instance(&mut self, instance: &Instance, site: &Call) -> Result<()> {
        let at = instance.name.at;
        let mut args = Vec::new();
        for (port, expr) in &instance.inputs {
            let value = match &site.inputs[&port.text] {
                Some(kind) => self.operand(expr, kind)?,
                None => {
                    let ExprKind::Ref(name) = &expr.kind else {
                        return Err(unsupported(expr.at, "expected a direct control connection"));
                    };
                    ident(name).into_owned()
                }
            };
            args.push(format!(".{}({value})", ident(&port.text)));
        }
        args.extend_from_slice(&site.outputs);
        let mut decl = format!("  {}", ident(&site.target));
        if !site.overrides.is_empty() {
            write!(decl, " #({})", site.overrides.join(", ")).unwrap();
        }
        write!(
            decl,
            " {}({});",
            ident(&instance.name.text),
            args.join(", ")
        )
        .unwrap();
        self.body.push((at, decl));
        Ok(())
    }
}

pub(super) fn describe(info: &mut Value, build: &Build, symbol: &str, module: &Module) {
    let mut ports = serde_json::Map::new();
    for port in &module.ports {
        let spelling = match &port.ty {
            Type::Clock => "clock".into(),
            Type::Reset => "reset".into(),
            Type::Bit => "bit".into(),
            Type::Uint(w) => format!("uint[{w}]"),
            Type::Sint(w) => format!("sint[{w}]"),
            Type::Named(name) => name.text.clone(),
        };
        ports.insert(
            port.name.text.clone(),
            json!({
                "at":port.name.at, "direction":if port.input {"input"} else {"output"},
                "type":spelling,
            }),
        );
    }
    info["ports"] = Value::Object(ports);
    let expressions = |pairs: &[(Name, Expr)]| -> Value {
        Value::Object(
            pairs
                .iter()
                .map(|(key, v)| (key.text.clone(), json!(v.to_string())))
                .collect(),
        )
    };
    let mut calls = serde_json::Map::new();
    for binding in &module.blocks[0].bindings {
        if let Binding::Instance(i) = binding {
            calls.insert(
                i.name.text.clone(),
                json!({
                    "at":i.name.at, "module":i.module.text,
                    "parameters":expressions(&i.params), "inputs":expressions(&i.inputs),
                }),
            );
        }
    }
    for i in &build.definitions[symbol].design.instances {
        calls[&i.name]["module"] = json!(build.definitions[&i.definition].design.module);
    }
    info["instances"] = Value::Object(calls);
}
