//! Check every pure function once, in dependency order. A call copies the
//! already typed combinational graph to the caller's current clock domain.
use super::*;
use crate::ir::{dependency_order, Node};
use crate::syntax::{ExprKind, Function};
use std::{mem, sync::Arc};

#[derive(Default)]
pub(super) struct Functions {
    templates: BTreeMap<String, Arc<Template>>,
    used: usize,
}

struct Template {
    #[cfg(feature = "experimental-data")]
    layouts: BTreeMap<String, crate::ir::SharedLayout>,
    #[cfg(feature = "experimental-data")]
    output: Option<crate::ir::SharedLayout>,
    signals: Vec<Signal>,
    nodes: Vec<Node>,
    arity: usize,
    result: Id,
    cost: usize,
}

impl Functions {
    pub(super) fn contains(&self, name: &str) -> bool {
        self.templates.contains_key(name)
    }

    // Bound amplification even when an unused function calls the same
    // earlier function twice at each level. Account for duplicated names
    // and literals in addition to the number of nodes and wires.
    fn charge(&mut self, units: usize, at: Span) -> Result<()> {
        self.used = self.used.saturating_add(units);
        if self.used > 1 << 18 {
            return Err(Error::new(
                at,
                "E_LIMIT",
                "function expansion exceeds 262144 units",
            ));
        }
        Ok(())
    }
}

// The parser bounds each individual expression. The graph of declarations
// may be much deeper, so use the iterative hardware dependency walker.
fn calls(e: &Expr, indices: &BTreeMap<&str, usize>, out: &mut Vec<Id>) {
    match &e.kind {
        ExprKind::Number(_) | ExprKind::Ref(_) => (),
        ExprKind::Call(name, args) => {
            if let Some(&id) = indices.get(name.as_str()) {
                out.push(id);
            }
            for arg in args {
                calls(arg, indices, out);
            }
        }
        ExprKind::Binary(_, l, r) => {
            calls(l, indices, out);
            calls(r, indices, out);
        }
        ExprKind::Not(v) => calls(v, indices, out),
        ExprKind::Mux(c, t, f) => {
            calls(c, indices, out);
            calls(t, indices, out);
            calls(f, indices, out);
        }
    }
}

impl Builder {
    pub(super) fn check_functions(&mut self, declarations: &[Function]) -> Result<()> {
        if declarations.is_empty() {
            return Ok(());
        }
        let mut indices = BTreeMap::new();
        for (id, f) in declarations.iter().enumerate() {
            let name = &f.name;
            if matches!(
                name.text.as_str(),
                "shl" | "shr" | "sar" | "repeat" | "umul" | "smul" | "pack" | "enum_valid"
            ) {
                return Err(Error::new(
                    name.at,
                    "E_NAME",
                    format!("{} is a built-in function", name.text),
                ));
            }
            self.declare(name)?;
            indices.insert(name.text.as_str(), id);
        }
        let order = dependency_order(declarations.len(), |id, out| {
            let f = &declarations[id];
            for (_, _, expr) in &f.locals {
                calls(expr, &indices, out);
            }
            calls(&f.result, &indices, out);
        })
        .map_err(|cycle| {
            let path = cycle
                .iter()
                .map(|&id| declarations[id].name.text.as_str())
                .collect::<Vec<_>>()
                .join(" -> ");
            Error::new(
                declarations[cycle[0]].name.at,
                "E_RECURSION",
                format!("recursive function call: {path}"),
            )
        })?;

        // Before any clock-domain bindings or hardware equations, replace
        // the port scope with a closed scope. Module constants stay visible.
        #[cfg(feature = "experimental-data")]
        let layouts = mem::take(&mut self.design.layouts);
        let names = mem::take(&mut self.names);
        let index = mem::take(&mut self.index);
        let signals = mem::take(&mut self.design.signals);
        let nodes = mem::take(&mut self.design.nodes);
        for id in order {
            let f = &declarations[id];
            let body = self.function_template(f)?;
            self.functions
                .templates
                .insert(f.name.text.clone(), Arc::new(body));
            self.names.clear();
            self.index.clear();
        }
        #[cfg(feature = "experimental-data")]
        {
            self.design.layouts = layouts;
        }
        self.names = names;
        self.index = index;
        self.design.signals = signals;
        self.design.nodes = nodes;
        Ok(())
    }

    fn function_local(&mut self, name: &Name, ty: Type, role: Role) -> Result<()> {
        #[cfg(feature = "experimental-data")]
        if self.types.contains_key(&name.text) {
            return Err(Error::new(
                name.at,
                "E_DUP",
                "name conflicts with data type",
            ));
        }
        if self.constants.contains_key(&name.text) {
            return Err(Error::new(
                name.at,
                "E_DUP",
                format!("{} shadows an elaboration constant", name.text),
            ));
        }
        self.signal(name, ty, role)
    }

    fn function_template(&mut self, f: &Function) -> Result<Template> {
        for (name, annotation) in &f.inputs {
            let ty = self.ty(annotation)?;
            #[cfg(feature = "experimental-data")]
            self.tag(name, annotation)?;
            self.function_local(name, ty, Role::Input)?;
        }
        let ty = self.ty(&f.output)?;
        for (name, annotation, expr) in &f.locals {
            let bind = if let Some(annotation) = annotation {
                let ty = self.ty(annotation)?;
                #[cfg(feature = "experimental-data")]
                self.tag(name, annotation)?;
                self.destination(name, expr, ty)?
            } else {
                let v = self.expr(expr, None)?;
                #[cfg(feature = "experimental-data")]
                let v = self.infer_layout(name, v);
                v.node(expr.at)?
            };
            self.function_local(name, self.design.nodes[bind].ty, Role::Let { bind })?;
        }
        #[cfg(feature = "experimental-data")]
        let output = if let syntax::Type::Named(name) = &f.output {
            Some(self.layout(name)?)
        } else {
            None
        };
        #[cfg(feature = "experimental-data")]
        let result = if let Some(layout) = &output {
            self.packed_operand(&f.result, layout)?
        } else {
            self.operand(&f.result, ty)?
        };
        #[cfg(not(feature = "experimental-data"))]
        let result = self.operand(&f.result, ty)?;
        let signals = mem::take(&mut self.design.signals);
        let nodes = mem::take(&mut self.design.nodes);
        let mut cost = signals.len() + nodes.len() + 2;
        for wire in &signals {
            cost += wire.name.len().div_ceil(16);
        }
        for node in &nodes {
            cost += match &node.op {
                Op::Ref(s) => s.len().div_ceil(16),
                Op::Const(n) => n.bits().div_ceil(128) as usize,
                _ => 0,
            };
        }
        self.functions.charge(cost, f.name.at)?;
        Ok(Template {
            #[cfg(feature = "experimental-data")]
            layouts: mem::take(&mut self.design.layouts),
            #[cfg(feature = "experimental-data")]
            output,
            signals,
            nodes,
            arity: f.inputs.len(),
            result,
            cost,
        })
    }

    pub(super) fn invoke(&mut self, name: &str, args: &[Expr], at: Span) -> Result<expr::Value> {
        let body = Arc::clone(&self.functions.templates[name]);
        if body.arity != args.len() {
            return Err(Error::new(
                at,
                "E_CALL",
                format!(
                    "{name} expects {} arguments, got {}",
                    body.arity,
                    args.len()
                ),
            ));
        }
        // Check every argument in caller scope, even when the function
        // ignores it. A compound argument drives just one formal wire.
        let mut actuals = Vec::with_capacity(args.len());
        for (expr, formal) in args.iter().zip(&body.signals) {
            #[cfg(feature = "experimental-data")]
            if let Some(layout) = body.layouts.get(&formal.name) {
                actuals.push(self.packed_operand(expr, layout)?);
                continue;
            }
            actuals.push(self.operand(expr, formal.ty)?);
        }
        let prefix = format!("xdl$fn${name}${}$", self.design.signals.len());
        let count = body.signals.len() + body.nodes.len() + 2;
        let cost = body
            .cost
            .saturating_add(count.saturating_mul(prefix.len().div_ceil(16)));
        self.functions.charge(cost, at)?;
        let base = self.design.nodes.len();
        for node in &body.nodes {
            let op = match &node.op {
                Op::Ref(s) => Op::Ref(format!("{prefix}{s}")),
                Op::Const(n) => Op::Const(n.clone()),
                Op::Not(v) => Op::Not(base + v),
                Op::Binary(op, a, b) => Op::Binary(*op, base + a, base + b),
                Op::Mux(c, t, f) => Op::Mux(base + c, base + t, base + f),
                Op::Slice { value, low } => Op::Slice {
                    value: base + value,
                    low: *low,
                },
            };
            self.node(node.at, node.ty, op);
        }
        for (i, signal) in body.signals.iter().enumerate() {
            let bind = match signal.role {
                Role::Input => actuals[i],
                Role::Let { bind } => base + bind,
                _ => unreachable!("function templates contain only data wires"),
            };
            let wire = Name {
                text: format!("{prefix}{}", signal.name),
                at: signal.at,
            };
            self.signal(&wire, signal.ty, Role::Let { bind })?;
        }
        // Anchor the final wire at the call as well as retaining the body
        // expression's own locations. '$' is unavailable to source locals.
        let result = Name {
            text: format!("{prefix}$result"),
            at,
        };
        let ty = body.nodes[body.result].ty;
        self.signal(
            &result,
            ty,
            Role::Let {
                bind: base + body.result,
            },
        )?;
        let id = self.node(at, ty, Op::Ref(result.text));
        #[cfg(feature = "experimental-data")]
        if let Some(layout) = &body.output {
            return Ok(expr::Value::Packed(id, layout.clone()));
        }
        Ok(expr::Value::Hardware(id))
    }
}
