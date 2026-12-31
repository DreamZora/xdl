//! Check every pure function once, in dependency order. A call copies the
//! already typed combinational graph to the caller's current clock domain.
use super::*;
use crate::ir::{dependency_order, Node};
#[cfg(feature = "named-data")]
use crate::ir::{Layout, LayoutBody, SharedLayout};
use crate::syntax::{ExprKind, Function};
use std::{mem, sync::Arc};

#[cfg(all(feature = "named-data", feature = "static-generate"))]
mod arrays;
#[cfg(feature = "named-data")]
mod numeric;

#[derive(Default)]
pub(super) struct Functions {
    templates: BTreeMap<String, Arc<Template>>,
    #[cfg(feature = "named-data")]
    results: numeric::Results,
    used: usize,
    #[cfg(feature = "named-data")]
    scope: BTreeMap<String, (usize, Option<Name>)>,
    #[cfg(feature = "named-data")]
    slots: BTreeMap<Id, usize>,
}

struct Template {
    #[cfg(feature = "named-data")]
    rules: Vec<(numeric::Shape, Span)>,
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
        #[cfg(all(feature = "named-data", feature = "static-generate"))]
        if matches!(name, "array_map" | "array_reduce") && !indices.contains_key(name) {
            if let Some(Expr {
                kind: ExprKind::Ref(callback),
                ..
            }) = args.last()
            {
                if let Some(&id) = indices.get(callback.as_str()) {
                    out.push(id);
                }
            }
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
                    || self.design.bool_parameters.contains_key(&param.text)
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
        if self.constants.contains_key(&name.text)
            || self.design.bool_parameters.contains_key(&name.text)
            || self.lists.contains_key(&name.text)
        {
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
        let (result, output) = match &f.output {
            syntax::Type::Named(t) if t.text == syntax::INFERRED_RESULT => {
                match self.expr(&f.result, None)? {
                    expr::Value::Packed(id, shape) if self.functions.number(&shape).is_some() => {
                        (id, Some(shape))
                    }
                    expr::Value::Hardware(id)
                        if matches!(self.design.nodes[id].ty, Type::Uint(_) | Type::Sint(_)) =>
                    {
                        (id, None)
                    }
                    _ => {
                        return Err(Error::new(
                            f.result.at,
                            "E_TYPE",
                            "auto requires a typed numeric result",
                        ))
                    }
                }
            }
            syntax::Type::Named(t) => {
                let output = self.layout(t)?;
                (self.packed_operand(&f.result, &output)?, Some(output))
            }
            ty => (self.operand(&f.result, self.ty(ty)?)?, None),
        };
        #[cfg(not(feature = "named-data"))]
        let result = self.operand(&f.result, self.ty(&f.output)?)?;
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
            rules: self.functions.take_rules(),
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
        &mut self,
        name: &str,
        body: &Template,
        supplied: &[(Name, syntax::Type)],
        at: Span,
        mut infer: impl FnMut(&mut Self, usize) -> Result<Option<SharedLayout>>,
    ) -> Result<Vec<SharedLayout>> {
        let mut found = BTreeMap::new();
        for (key, ty) in supplied {
            if !body.parameters.contains_key(&key.text) {
                return Err(Error::new(
                    key.at,
                    "E_PARAM",
                    format!("{name} has no type parameter {}", key.text),
                ));
            }
            if found.contains_key(key.text.as_str()) {
                return Err(Error::new(
                    key.at,
                    "E_DUP",
                    format!("duplicate type argument {}", key.text),
                ));
            }
            let layout = match ty {
                syntax::Type::Named(t) => self.layout(t)?,
                _ => Layout::word(self.ty(ty)?, key.at)?,
            };
            found.insert(key.text.as_str(), (key.at, layout));
        }

        // Only declared input occurrences constrain a free parameter. A
        // literal supplies no width and an output is never an input hint.
        if found.len() != body.parameters.len() {
            for (i, formal) in body.signals.iter().take(body.arity).enumerate() {
                let Some(l) = body.layouts.get(&formal.name) else {
                    continue;
                };
                if body.parameters.contains_key(&l.name) && !found.contains_key(l.name.as_str()) {
                    if let Some(actual) = infer(self, i)? {
                        found.insert(&l.name, (at, actual));
                    }
                }
            }
        }
        let mut actuals = Vec::with_capacity(body.parameters.len() + body.rules.len());
        for (param, (_, kind)) in &body.parameters {
            let Some((site, layout)) = found.remove(param.as_str()) else {
                return Err(Error::new(
                    at,
                    "E_PARAM",
                    format!("cannot infer {name}.{param}; specify {param} = a payload type"),
                ));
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
                        site,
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
        self.functions
            .resolve_widths(body, &mut actuals)
            .map_err(|e| {
                Error::new(at, e.code, format!("in {name}: {}", e.message))
                    .related(&self.design.source, e.at)
            })?;
        Ok(actuals)
    }

    fn template(&self, name: &str, arity: usize, at: Span) -> Result<Arc<Template>> {
        let body = self
            .functions
            .templates
            .get(name)
            .cloned()
            .ok_or_else(|| Error::new(at, "E_CALL", format!("unknown pure function {name}")))?;
        if body.arity != arity {
            return Err(Error::new(
                at,
                "E_CALL",
                format!("{name} expects {} arguments, got {arity}", body.arity),
            ));
        }
        Ok(body)
    }

    // Delay unsized branches until another argument has fixed their width.
    // This makes sum(flag ? 1 : 2, x) as inferable as sum(x, flag ? 1 : 2).
    #[cfg(feature = "named-data")]
    fn needs_hint(&self, arg: &Expr) -> bool {
        match &arg.kind {
            ExprKind::Number(_) | ExprKind::PackedWidth(_) => true,
            ExprKind::Ref(name) => self.constants.contains_key(name),
            ExprKind::Call(name, _) => self.constant_call(name),
            ExprKind::Binary(op, _, _) => expr::natural_operator(op),
            ExprKind::Mux(_, a, b) => self.needs_hint(a) && self.needs_hint(b),
            _ => false,
        }
    }

    pub(super) fn invoke(
        &mut self,
        name: &str,
        _types: &[(Name, syntax::Type)],
        args: &[Expr],
        at: Span,
    ) -> Result<expr::Value> {
        let body = self.template(name, args.len(), at)?;
        #[cfg(feature = "named-data")]
        let mut checked = BTreeMap::new();
        #[cfg(feature = "named-data")]
        let types = self.function_types(name, &body, _types, at, |b, i| {
            let arg = &args[i];
            if b.needs_hint(arg) {
                return Ok(None);
            }
            let value = b.expr(arg, None)?;
            let layout = match &value {
                expr::Value::Hardware(id) => Some(Layout::word(b.design.nodes[*id].ty, arg.at)?),
                expr::Value::Packed(_, l) => Some(l.clone()),
                _ => None,
            };
            // Reuse typed expressions; inferring a parameter must not
            // duplicate nested calls or their elaboration costs.
            checked.insert(i, value);
            Ok(layout)
        })?;
        let mut actuals = Vec::with_capacity(args.len());
        for (expr, formal) in args.iter().zip(&body.signals) {
            #[cfg(feature = "named-data")]
            if let Some(layout) = body.layouts.get(&formal.name) {
                let actual = body
                    .parameters
                    .get(&layout.name)
                    .map_or(layout, |(slot, _)| &types[*slot]);
                let id = match (checked.remove(&actuals.len()), &actual.body) {
                    (Some(value), LayoutBody::Word(ty)) => self.fit(value, *ty, expr.at)?,
                    (Some(expr::Value::Packed(id, l)), _) if l == *actual => id,
                    (Some(_), _) => {
                        return Err(Error::new(
                            expr.at,
                            "E_TYPE",
                            format!("expected {}", actual.name),
                        ))
                    }
                    (None, LayoutBody::Word(ty)) => self.operand(expr, *ty)?,
                    (None, _) => self.packed_operand(expr, actual)?,
                };
                actuals.push(id);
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
        if let Some(layout) = body.result_layout(&types) {
            if !matches!(layout.body, LayoutBody::Word(_)) {
                return Ok(expr::Value::Packed(id, layout.clone()));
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
        let prefix = format!("xumi$fn${name}${}$", self.design.signals.len());
        let count = body.signals.len() + body.nodes.len() + 2;
        let cost = body
            .cost
            .saturating_add(count.saturating_mul(prefix.len().div_ceil(16)));
        self.functions.charge(cost, at)?;
        // A signed widening sum or comparison may expand into several
        // nodes. Remap IDs rather than assuming a constant index offset.
        let mut nodes = Vec::with_capacity(body.nodes.len());
        for node in &body.nodes {
            let op = match &node.op {
                Op::Ref(s) => Op::Ref(format!("{prefix}{s}")),
                Op::Const(n) => Op::Const(n.clone()),
                Op::Not(v) => Op::Not(nodes[*v]),
                Op::Binary(op, a, b) => {
                    #[cfg(feature = "named-data")]
                    if let Some(slot) = body.slots.get(a) {
                        if let Some(id) = self.specialize_numeric(
                            *op,
                            nodes[*a],
                            nodes[*b],
                            &types[*slot],
                            node.at,
                        )? {
                            nodes.push(id);
                            continue;
                        }
                    }
                    Op::Binary(*op, nodes[*a], nodes[*b])
                }
                Op::Mux(c, t, f) => Op::Mux(nodes[*c], nodes[*t], nodes[*f]),
                Op::Slice { value, low } => Op::Slice {
                    value: nodes[*value],
                    low: *low,
                },
            };
            let ty = node.ty;
            #[cfg(feature = "named-data")]
            let ty = if let Some(slot) = body.slots.get(&nodes.len()) {
                let actual = &types[*slot];
                self.functions.record_type(self.design.nodes.len(), actual);
                actual.carrier()
            } else {
                ty
            };
            nodes.push(self.node(node.at, ty, op));
        }
        for (i, signal) in body.signals.iter().enumerate() {
            let bind = match signal.role {
                Role::Input => actuals[i],
                Role::Let { bind } => nodes[bind],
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
        let ty = self.design.nodes[nodes[body.result]].ty;
        self.signal(
            &result,
            ty,
            Role::Let {
                bind: nodes[body.result],
            },
        )?;
        Ok(self.node(at, ty, Op::Ref(result.text)))
    }
}

#[cfg(feature = "named-data")]
impl Template {
    fn result_layout<'a>(&'a self, types: &'a [SharedLayout]) -> Option<&'a SharedLayout> {
        let layout = self.output.as_ref()?;
        Some(
            self.slots
                .get(&self.result)
                .map_or(layout, |slot| &types[*slot]),
        )
    }
}
