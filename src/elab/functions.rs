//! Check every pure function once, in dependency order. A call copies the
//! already typed combinational graph to the caller's current clock domain.
use super::*;
use crate::ir::{dependency_order, Node};
#[cfg(feature = "named-data")]
use crate::ir::{Layout, LayoutBody, SharedLayout};
use crate::syntax::{ExprKind, Function};
use std::{mem, sync::Arc};

#[derive(Default)]
pub(super) struct Functions {
    templates: BTreeMap<String, Arc<Template>>,
    used: usize,
    #[cfg(feature = "named-data")]
    scope: BTreeMap<String, (usize, Option<Name>)>,
    #[cfg(feature = "named-data")]
    slots: BTreeMap<Id, usize>,
}

struct Template {
    #[cfg(feature = "named-data")]
    parameters: BTreeMap<String, (usize, Option<Name>)>,
    #[cfg(feature = "named-data")]
    slots: BTreeMap<Id, usize>,
    #[cfg(feature = "named-data")]
    layouts: BTreeMap<String, crate::ir::SharedLayout>,
    #[cfg(feature = "named-data")]
    output: Option<crate::ir::SharedLayout>,
    signals: Vec<Signal>,
    nodes: Vec<Node>,
    arity: usize,
    result: Id,
    cost: usize,
}

impl Functions {
    #[cfg(feature = "named-data")]
    pub(super) fn require_concrete(&self, name: &str, at: Span) -> Result<()> {
        if self.scope.contains_key(name) {
            return Err(Error::new(
                at,
                "E_TYPE",
                format!("{name} is a function parameter; inspect its representation in the caller"),
            ));
        }
        Ok(())
    }

    #[cfg(feature = "named-data")]
    pub(super) fn record_type(&mut self, id: Id, layout: &Layout) {
        if !matches!(layout.body, LayoutBody::Parameter(_)) {
            return;
        }
        if let Some((slot, _)) = self.scope.get(&layout.name) {
            self.slots.insert(id, *slot);
        }
    }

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
    let mut call = |name: &str, args: &[Expr]| {
        if let Some(&id) = indices.get(name) {
            out.push(id);
        }
        for arg in args {
            calls(arg, indices, out);
        }
    };
    match &e.kind {
        #[cfg(feature = "named-data")]
        ExprKind::WordArgument(_) => (),
        ExprKind::Number(_) | ExprKind::Ref(_) | ExprKind::PackedWidth(_) => (),
        #[cfg(feature = "named-data")]
        ExprKind::GenericCall(f) => call(&f.name, &f.args),
        ExprKind::Call(name, args) => call(name, args),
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
        #[cfg(feature = "named-data")]
        let layouts = mem::take(&mut self.design.layouts);
        let names = mem::take(&mut self.names);
        let index = mem::take(&mut self.index);
        let signals = mem::take(&mut self.design.signals);
        let nodes = mem::take(&mut self.design.nodes);
        for id in order {
            let f = &declarations[id];
            #[cfg(feature = "named-data")]
            for (param, kind) in &f.parameters {
                if self.types.contains_key(&param.text)
                    || self.constants.contains_key(&param.text)
                    || self.lists.contains_key(&param.text)
                    || self.callables.contains(&param.text)
                {
                    return Err(Error::new(
                        param.at,
                        "E_DUP",
                        format!("{} shadows a declaration", param.text),
                    ));
                }
                self.declare_type(param)?;
                self.functions
                    .scope
                    .insert(param.text.clone(), (0, kind.clone()));
                // The physical type is not known here. Type-check once with an opaque
                // logical identity, recording which nodes need a carrier at each call.
                self.types.insert(
                    param.text.clone(),
                    Arc::new(Layout {
                        name: param.text.clone(),
                        width: 1,
                        depth: 0,
                        size: 0,
                        body: LayoutBody::Parameter(Layout::word(Type::Bit, param.at)?),
                    }),
                );
            }
            // Template and caller both iterate the parameter map in lexical order.
            #[cfg(feature = "named-data")]
            for (slot, (index, _)) in self.functions.scope.values_mut().enumerate() {
                *index = slot;
            }
            let body = self.function_template(f)?;
            #[cfg(feature = "named-data")]
            for (param, _) in &f.parameters {
                self.types.remove(&param.text);
            }
            self.functions
                .templates
                .insert(f.name.text.clone(), Arc::new(body));
            self.names.clear();
            self.index.clear();
        }
        #[cfg(feature = "named-data")]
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
        #[cfg(feature = "named-data")]
        if self.types.contains_key(&name.text) {
            return Err(Error::new(
                name.at,
                "E_DUP",
                "name conflicts with data type",
            ));
        }
        if self.constants.contains_key(&name.text) || self.lists.contains_key(&name.text) {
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
            #[cfg(feature = "named-data")]
            self.tag(name, annotation)?;
            self.function_local(name, ty, Role::Input)?;
        }
        let ty = self.ty(&f.output)?;
        for (name, annotation, expr) in &f.locals {
            let bind = if let Some(annotation) = annotation {
                let ty = self.ty(annotation)?;
                #[cfg(feature = "named-data")]
                self.tag(name, annotation)?;
                self.destination(name, expr, ty)?
            } else {
                let v = self.expr(expr, None)?;
                #[cfg(feature = "named-data")]
                let v = self.infer_layout(name, v);
                v.node(expr.at)?
            };
            self.function_local(name, self.design.nodes[bind].ty, Role::Let { bind })?;
        }
        #[cfg(feature = "named-data")]
        let output = if let syntax::Type::Named(name) = &f.output {
            Some(self.layout(name)?)
        } else {
            None
        };
        #[cfg(feature = "named-data")]
        let result = if let Some(layout) = &output {
            self.packed_operand(&f.result, layout)?
        } else {
            self.operand(&f.result, ty)?
        };
        #[cfg(not(feature = "named-data"))]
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
            #[cfg(feature = "named-data")]
            parameters: mem::take(&mut self.functions.scope),
            #[cfg(feature = "named-data")]
            slots: mem::take(&mut self.functions.slots),
            #[cfg(feature = "named-data")]
            layouts: mem::take(&mut self.design.layouts),
            #[cfg(feature = "named-data")]
            output,
            signals,
            nodes,
            arity: f.inputs.len(),
            result,
            cost,
        })
    }

    #[cfg(feature = "named-data")]
    fn function_types(
        &self,
        name: &str,
        body: &Template,
        types: &[(Name, syntax::Type)],
        at: Span,
    ) -> Result<Vec<SharedLayout>> {
        let mut supplied = BTreeMap::new();
        for (key, ty) in types {
            if !body.parameters.contains_key(&key.text) {
                return Err(Error::new(
                    key.at,
                    "E_PARAM",
                    format!("{name} has no type parameter {}", key.text),
                ));
            }
            if supplied.insert(key.text.as_str(), (key, ty)).is_some() {
                return Err(Error::new(
                    key.at,
                    "E_DUP",
                    format!("duplicate type argument {}", key.text),
                ));
            }
        }
        let mut actuals = Vec::with_capacity(body.parameters.len());
        for (param, (_, kind)) in &body.parameters {
            let Some(&(key, ty)) = supplied.get(param.as_str()) else {
                return Err(Error::new(
                    at,
                    "E_PARAM",
                    format!("{name} requires {param} = a payload type"),
                ));
            };
            let layout = match ty {
                syntax::Type::Named(t) => self.layout(t)?,
                _ => Layout::word(self.ty(ty)?, key.at)?,
            };
            if let Some(required) = kind {
                let actual = match self.functions.scope.get(&layout.name) {
                    Some((_, constraint)) if matches!(layout.body, LayoutBody::Parameter(_)) => {
                        constraint.as_ref().map_or("type", |k| &k.text)
                    }
                    _ => payload::kind(&layout),
                };
                if !payload::accepts(&required.text, actual) {
                    return Err(Error::new(
                        key.at,
                        "E_CONSTRAINT",
                        format!(
                            "{name}.{param} requires type({}), got {} ({actual})",
                            required.text, layout.name
                        ),
                    )
                    .related(&self.design.source, required.at));
                }
            }
            actuals.push(layout);
        }
        Ok(actuals)
    }

    pub(super) fn invoke(
        &mut self,
        name: &str,
        _types: &[(Name, syntax::Type)],
        args: &[Expr],
        at: Span,
    ) -> Result<expr::Value> {
        let body = self
            .functions
            .templates
            .get(name)
            .cloned()
            .ok_or_else(|| Error::new(at, "E_CALL", format!("unknown pure function {name}")))?;
        #[cfg(feature = "named-data")]
        let types = self.function_types(name, &body, _types, at)?;
        #[cfg(feature = "named-data")]
        let resolve = |layout: &SharedLayout| {
            body.parameters
                .get(&layout.name)
                .map_or_else(|| layout.clone(), |(slot, _)| types[*slot].clone())
        };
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
            #[cfg(feature = "named-data")]
            if let Some(layout) = body.layouts.get(&formal.name) {
                let actual = resolve(layout);
                actuals.push(match actual.body {
                    LayoutBody::Word(ty) => self.operand(expr, ty)?,
                    _ => self.packed_operand(expr, &actual)?,
                });
                continue;
            }
            actuals.push(self.operand(expr, formal.ty)?);
        }
        let id = self.expand_call(
            name,
            &body,
            at,
            &actuals,
            #[cfg(feature = "named-data")]
            &types,
        )?;
        #[cfg(feature = "named-data")]
        if let Some(layout) = &body.output {
            let actual = resolve(layout);
            if !matches!(actual.body, LayoutBody::Word(_)) {
                return Ok(expr::Value::Packed(id, actual));
            }
        }
        Ok(expr::Value::Hardware(id))
    }

    fn expand_call(
        &mut self,
        name: &str,
        body: &Template,
        at: Span,
        actuals: &[Id],
        #[cfg(feature = "named-data")] types: &[SharedLayout],
    ) -> Result<Id> {
        let prefix = format!("xdl$fn${name}${}$", self.design.signals.len());
        let count = body.signals.len() + body.nodes.len() + 2;
        let cost = body
            .cost
            .saturating_add(count.saturating_mul(prefix.len().div_ceil(16)));
        self.functions.charge(cost, at)?;
        let base = self.design.nodes.len();
        for (_index, node) in body.nodes.iter().enumerate() {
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
            let ty = node.ty;
            #[cfg(feature = "named-data")]
            let ty = if let Some(slot) = body.slots.get(&_index) {
                let actual = &types[*slot];
                self.functions.record_type(self.design.nodes.len(), actual);
                actual.carrier()
            } else {
                ty
            };
            self.node(node.at, ty, op);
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
            self.signal(&wire, self.design.nodes[bind].ty, Role::Let { bind })?;
        }
        // Anchor the final wire at the call as well as retaining the body
        // expression's own locations. '$' is unavailable to source locals.
        let result = Name {
            text: format!("{prefix}$result"),
            at,
        };
        let ty = self.design.nodes[base + body.result].ty;
        self.signal(
            &result,
            ty,
            Role::Let {
                bind: base + body.result,
            },
        )?;
        Ok(self.node(at, ty, Op::Ref(result.text)))
    }
}
