//! A named width can introduce a dependency from a constant back to a layout.
//! Compute the actual layout once; a width query reads that result, never a signal.
use super::*;

impl Builder {
    pub(super) fn packed_width(&self, ty: &syntax::Type, at: Span) -> Result<BigUint> {
        if matches!(ty, syntax::Type::Clock | syntax::Type::Reset) {
            return Err(Error::new(at, "E_TYPE", "expected a packed data type"));
        }
        #[cfg(all(feature = "pure-functions", feature = "named-data"))]
        if let syntax::Type::Named(name) = ty {
            self.functions.require_concrete(&name.text, name.at)?;
        }
        Ok(self.ty(ty)?.width().into())
    }

    pub(super) fn prepare_layouts(&mut self, m: &Module) -> Result<bool> {
        #[cfg(feature = "named-data")]
        if !m.data.is_empty() && named::needs_order(m) {
            named::prepare(self, m)?;
            return Ok(true);
        }
        #[cfg(not(feature = "named-data"))]
        let _ = m;
        Ok(false)
    }
}

#[cfg(feature = "named-data")]
mod named {
    use super::*;
    use crate::ir::dependency_order;
    use syntax::{DataDecl, ExprKind, Type as Ty};

    // Descend into type arguments too: $packed_width(uint[$packed_width(T)]).
    fn references(e: &Expr, visit: &mut impl FnMut(&str, Span, bool)) {
        match &e.kind {
            ExprKind::Ref(name) => visit(name, e.at, false),
            ExprKind::PackedWidth(ty) | ExprKind::WordArgument(ty) => match ty.as_ref() {
                Ty::Named(t) => visit(&t.text, t.at, true),
                Ty::Uint(width) | Ty::Sint(width) => references(width, visit),
                _ => {}
            },
            #[cfg(all(feature = "pure-functions", feature = "named-data"))]
            ExprKind::GenericCall(..) => (), // never a constant
            ExprKind::Call(op, args) => {
                for (i, a) in args.iter().enumerate() {
                    // A projection reads the whole declaration. The field is
                    // a label, never an independently visible constant.
                    if (i == 0 && (syntax::list_builtin(op) || op == "$map"))
                        || matches!(op.as_str(), "$gather" | "$concat" | "$filter")
                    {
                        if let ExprKind::Ref(path) = &a.kind {
                            visit(path.split('.').next().unwrap(), a.at, false);
                            continue;
                        }
                    }
                    references(a, visit);
                }
            }
            ExprKind::Not(arg) => references(arg, visit),
            ExprKind::Binary(_, a, b) => {
                references(a, visit);
                references(b, visit);
            }
            ExprKind::Mux(cond, a, b) => {
                references(cond, visit);
                references(a, visit);
                references(b, visit);
            }
            ExprKind::Number(_) => {}
        }
    }

    pub(super) fn needs_order(m: &Module) -> bool {
        fn query(e: &Expr) -> bool {
            let mut found = false;
            references(e, &mut |_, _, layout| found |= layout);
            found
        }
        let width = |ty: &Ty| matches!(ty, Ty::Uint(w) | Ty::Sint(w) if query(w));
        m.derived.iter().chain(&m.constants).any(|(_, e)| query(e))
            || m.constraints.iter().any(query)
            || m.ports.iter().any(|p| width(&p.ty))
            || m.data.iter().any(|t| {
                t.array
                    .as_ref()
                    .is_some_and(|a| a.shape.iter().any(query) || width(&a.element))
                    || t.fields
                        .iter()
                        .any(|(_, ty)| ty.as_ref().is_some_and(width))
            })
    }

    #[derive(Clone, Copy)]
    enum Item<'a> {
        Constant(&'a (Name, Expr)),
        Layout(&'a DataDecl),
    }

    impl<'a> Item<'a> {
        fn name(self) -> &'a Name {
            match self {
                Self::Constant((name, _)) => name,
                Self::Layout(decl) => &decl.name,
            }
        }
    }

    pub(super) fn prepare(builder: &mut Builder, m: &Module) -> Result<()> {
        let items: Vec<_> = m
            .derived
            .iter()
            .chain(&m.constants)
            .map(Item::Constant)
            .chain(m.data.iter().map(Item::Layout))
            .collect();
        let mut ids = BTreeMap::new();
        for (id, item) in items.iter().enumerate() {
            let name = item.name();
            if let Some(prev) = ids.insert(name.text.as_str(), id) {
                return Err(Error::new(
                    name.at,
                    "E_DUP",
                    format!("duplicate declaration of {}", name.text),
                )
                .related(&builder.design.source, items[prev].name().at));
            }
        }
        let mut edges = vec![vec![]; items.len()];
        for (id, item) in items.iter().enumerate() {
            let mut reference = |name: &str, at, query| {
                if let Some(&dep) = ids.get(name) {
                    edges[id].push((dep, at, query));
                }
            };
            match item {
                Item::Constant((_, e)) => references(e, &mut reference),
                Item::Layout(decl) => {
                    if let Some(array) = &decl.array {
                        for extent in &array.shape {
                            references(extent, &mut reference);
                        }
                        match &array.element {
                            Ty::Named(n) => reference(&n.text, n.at, false),
                            Ty::Uint(w) | Ty::Sint(w) => references(w, &mut reference),
                            _ => {}
                        }
                    }
                    for (_, field) in &decl.fields {
                        match field {
                            Some(Ty::Named(n)) => reference(&n.text, n.at, false),
                            Some(Ty::Uint(w) | Ty::Sint(w)) => references(w, &mut reference),
                            _ => {}
                        }
                    }
                }
            }
            // Sorting must not make a later ordinary declaration visible.
            for &(dep, at, query) in &edges[id] {
                if dep == id && matches!(item, Item::Constant(_)) {
                    // The graph walker reports the closed path and both sites.
                    continue;
                }
                if dep >= id && !query {
                    let name = &items[dep].name().text;
                    return Err(match items[dep] {
                        Item::Constant(_) => {
                            Error::new(at, "E_NAME", format!("unknown or unreadable value {name}"))
                        }
                        Item::Layout(_) => Error::new(
                            at,
                            "E_TYPE",
                            format!("undeclared or recursive data type {name}"),
                        ),
                    });
                }
            }
        }

        let order = dependency_order(items.len(), |id, stack| {
            stack.extend(edges[id].iter().rev().map(|edge| edge.0));
        })
        .map_err(|cycle| {
            let target = cycle[0];
            let last = cycle[cycle.len() - 2];
            let at = edges[last].iter().find(|edge| edge.0 == target).unwrap().1;
            let path = cycle
                .iter()
                .map(|&id| items[id].name().text.as_str())
                .collect::<Vec<_>>()
                .join(" -> ");
            Error::new(
                at,
                "E_CONST_CYCLE",
                format!("constant/layout cycle: {path}"),
            )
            .related(&builder.design.source, items[target].name().at)
        })?;
        for id in order {
            match items[id] {
                Item::Constant(pair) => builder.define_constants(std::slice::from_ref(pair))?,
                Item::Layout(decl) => builder.data_type(decl)?,
            }
        }
        Ok(())
    }
}
