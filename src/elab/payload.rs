//! A module checks opaque formals, but a shared definition and its hardware
//! expose the actual scalar types and named layouts. On a forwarded call,
//! substitute the *caller's* opaque names, never a previous caller's names.
use super::*;
use crate::ir::{Layout, LayoutBody, SharedLayout};
use crate::syntax::{ExprKind, Instance};

pub(super) fn kind(layout: &Layout) -> &'static str {
    match &layout.body {
        LayoutBody::Parameter(actual) => kind(actual),
        LayoutBody::Struct(_) => "struct",
        LayoutBody::Enum(_) => "enum",
        LayoutBody::Array { .. } => "array",
        LayoutBody::Word(Type::Bit) => "bit",
        LayoutBody::Word(Type::Uint(_)) => "uint",
        LayoutBody::Word(Type::Sint(_)) => "sint",
        _ => unreachable!("only concrete data types may be passed"),
    }
}

pub(super) fn accepts(required: &str, kind: &str) -> bool {
    required == kind
        || required == "word" && matches!(kind, "bit" | "uint" | "sint" | "int")
        || required == "int" && matches!(kind, "uint" | "sint")
}

impl Layout {
    pub(crate) fn word(ty: Type, at: Span) -> Result<SharedLayout> {
        let name = match ty {
            Type::Uint(_) => "uint",
            Type::Sint(_) => "sint",
            Type::Bit => "bit",
            _ => return Err(Error::new(at, "E_TYPE", "expected a payload word")),
        };
        match ty.width() {
            0 => Err(Error::new(at, "E_RANGE", "invalid zero width")),
            1..=1_048_576 => Ok(SharedLayout::new(Layout {
                name: name.into(),
                width: ty.width(),
                body: LayoutBody::Word(ty),
                depth: 0,
                size: 0,
            })),
            _ => Err(Error::new(
                at,
                "E_LIMIT",
                "packed payload exceeds 1048576 bits",
            )),
        }
    }
}

impl Builder {
    pub(super) fn bind_payloads(
        &mut self,
        module: &Module,
        arguments: Option<&Payloads>,
    ) -> Result<()> {
        for formal in module.type_parameters() {
            self.declare_type(formal)?;
            let Some(actual) = arguments.and_then(|a| a.get(&formal.text)) else {
                return Err(Error::new(
                    formal.at,
                    "E_PARAM",
                    format!(
                        "{} requires {} = a payload type",
                        module.name.text, formal.text
                    ),
                ));
            };
            if let Some(required) = module.type_constraints.get(&formal.text) {
                if !accepts(&required.text, kind(actual)) {
                    return Err(Error::new(
                        required.at,
                        "E_CONSTRAINT",
                        format!(
                            "{} requires type({}), got {} ({})",
                            formal.text,
                            required.text,
                            actual.name,
                            kind(actual)
                        ),
                    ));
                }
            }
            self.types.insert(
                formal.text.clone(),
                SharedLayout::new(Layout {
                    name: formal.text.clone(),
                    width: actual.width,
                    body: LayoutBody::Parameter(actual.clone()),
                    depth: actual.depth,
                    size: actual.size,
                }),
            );
        }
        if let Some(extra) =
            arguments.and_then(|args| args.keys().find(|n| !self.types.contains_key(*n)))
        {
            return Err(Error::new(
                module.name.at,
                "E_PARAM",
                format!("{} has no type parameter {extra}", module.name.text),
            ));
        }
        Ok(())
    }

    pub(super) fn payload_argument(&self, expr: &Expr) -> Result<Option<SharedLayout>> {
        match &expr.kind {
            ExprKind::Ref(name) => Ok(self.types.get(name).map(|layout| {
                if let LayoutBody::Parameter(actual) = &layout.body {
                    return actual.clone();
                }
                substitute(layout, &Payloads::new()).expect("named data has a layout")
            })),
            ExprKind::WordArgument(word) => {
                let ty = self.ty(word)?;
                Layout::word(ty, expr.at).map(Some)
            }
            _ => Ok(None),
        }
    }

    pub(crate) fn forward_payloads(&mut self, call: &Instance, ports: &Payloads) {
        let mut actuals = Payloads::new();
        for (formal, expr) in &call.params {
            if let ExprKind::Ref(name) = &expr.kind {
                if let Some(layout) = self.types.get(name) {
                    actuals.insert(formal.text.clone(), layout.clone());
                }
            }
        }
        if !actuals.is_empty() {
            let layouts = ports
                .iter()
                .filter_map(|(name, template)| {
                    substitute(template, &actuals).map(|layout| (name.clone(), layout))
                })
                .collect();
            self.forwarded.insert(call.name.text.clone(), layouts);
        }
    }

    pub(super) fn port_layout<'a>(
        &'a self,
        instance: Option<&str>,
        design: &'a Design,
        pin: &str,
    ) -> Option<&'a SharedLayout> {
        instance
            .and_then(|site| self.forwarded.get(site))
            .and_then(|pins| pins.get(pin))
            .or_else(|| design.layouts.get(pin))
    }
}

// A scalar binding has no named layout outside the generic. The field's
// carrier already distinguishes bit, uint[1] and sint[1]. Do not invent a
// nested layout that would reject the same record in its declaring module.
fn substitute(layout: &SharedLayout, actuals: &Payloads) -> Option<SharedLayout> {
    let body = match &layout.body {
        LayoutBody::Parameter(actual) => {
            if let Some(forwarded) = actuals.get(&layout.name) {
                return Some(forwarded.clone());
            }
            return (!matches!(actual.body, LayoutBody::Word(_))).then(|| actual.clone());
        }
        LayoutBody::Array {
            shape,
            element,
            nested: Some(inner),
        } => {
            let nested = substitute(inner, actuals);
            if nested
                .as_ref()
                .is_some_and(|n| SharedLayout::ptr_eq(n, inner))
            {
                return Some(layout.clone());
            }
            LayoutBody::Array {
                shape: shape.clone(),
                element: *element,
                nested,
            }
        }
        LayoutBody::Struct(fields) => {
            let mut updated = None;
            for (i, field) in fields.iter().enumerate() {
                let Some(inner) = &field.nested else { continue };
                let nested = substitute(inner, actuals);
                if !nested
                    .as_ref()
                    .is_some_and(|n| SharedLayout::ptr_eq(n, inner))
                {
                    updated.get_or_insert_with(|| fields.clone())[i].nested = nested;
                }
            }
            let Some(fields) = updated else {
                return Some(layout.clone());
            };
            LayoutBody::Struct(fields)
        }
        _ => return Some(layout.clone()),
    };
    Some(SharedLayout::new(Layout {
        name: layout.name.clone(),
        width: layout.width,
        body,
        depth: layout.depth,
        size: layout.size,
    }))
}

pub(crate) fn publish(design: &mut Design) -> Payloads {
    let mut templates = Payloads::new();
    let actuals = Payloads::new();
    for s in &design.signals {
        let Some(layout) = design.layouts.get_mut(&s.name) else {
            continue;
        };
        let result = substitute(layout, &actuals);
        if result
            .as_ref()
            .is_some_and(|new| SharedLayout::ptr_eq(new, layout))
        {
            continue;
        }
        if matches!(s.role, Role::Input | Role::Output { .. }) {
            templates.insert(s.name.clone(), layout.clone());
        }
        if let Some(new) = result {
            *layout = new;
        } else {
            design.layouts.remove(&s.name);
        }
    }
    templates
}
