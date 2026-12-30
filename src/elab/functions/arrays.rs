//! Elaborate a pure local function once per lane or adjacent pair. Validate
//! the entire callback signature even for a singleton reduction (zero calls).
use super::*;
use crate::elab::expr::Value;

fn element(layout: &Layout, at: Span) -> Result<(&[usize], SharedLayout)> {
    let LayoutBody::Array {
        shape,
        element,
        nested,
    } = &layout.body
    else {
        return Err(Error::new(at, "E_TYPE", "expected a concrete array"));
    };
    let ty = match nested {
        Some(ty) => ty.clone(),
        None => Layout::word(*element, at)?,
    };
    Ok((shape, ty))
}

impl Builder {
    pub(in crate::elab) fn array_apply(
        &mut self,
        target: Option<&Expr>,
        source: &Expr,
        function: &Expr,
        at: Span,
    ) -> Result<Value> {
        let ExprKind::Ref(name) = &function.kind else {
            return Err(Error::new(
                function.at,
                "E_CALL",
                "expected a local combinational function name",
            ));
        };
        let arity = if target.is_some() { 1 } else { 2 };
        let body = self.template(name, arity, function.at)?;
        let (input, layout) = self.array_source(source)?;
        let (shape, from) = element(&layout, source.at)?;
        let result = target.map(|e| self.array_target(e)).transpose()?;
        let to = if let Some(out) = &result {
            let (new_shape, to) = element(out, at)?;
            if shape != new_shape {
                return Err(Error::new(
                    at,
                    "E_TYPE",
                    format!("array_map requires shape {shape:?}, got {new_shape:?}"),
                ));
            }
            to
        } else {
            from.clone()
        };
        let types =
            self.function_types(name, &body, &[], function.at, |_, _| Ok(Some(from.clone())))?;
        for formal in body.signals.iter().take(arity) {
            let expected = match body.layouts.get(&formal.name) {
                Some(l) => body
                    .parameters
                    .get(&l.name)
                    .map_or(l, |(i, _)| &types[*i])
                    .clone(),
                None => Layout::word(formal.ty, formal.at)?,
            };
            if expected != from {
                return Err(Error::new(
                    function.at,
                    "E_TYPE",
                    format!(
                        "{name}.{} expects {} ({} bits), got {} ({} bits)",
                        formal.name, expected.name, expected.width, from.name, from.width
                    ),
                )
                .related(&self.design.source, formal.at));
            }
        }
        let actual = match body.result_layout(&types) {
            Some(l) => l.clone(),
            None => Layout::word(body.nodes[body.result].ty, function.at)?,
        };
        if to != actual {
            return Err(Error::new(
                function.at,
                "E_TYPE",
                format!(
                    "expected {} ({} bits), {name} returns {} ({} bits)",
                    to.name, to.width, actual.name, actual.width
                ),
            )
            .related(&self.design.source, body.nodes[body.result].at));
        }
        let count = shape.iter().product();
        self.charge_array(count, at)?;
        let input = self.word_wire("array", input, source.at)?;
        let mut words = Vec::with_capacity(count);
        for i in 0..count {
            let slice = self.node(
                source.at,
                from.carrier(),
                Op::Slice {
                    value: input,
                    low: i * from.width,
                },
            );
            words.push(slice);
        }
        let apply = |builder: &mut Builder, args: &[Id]| {
            builder.expand_call(name, &body, function.at, args, &types)
        };
        if let Some(layout) = result {
            for word in &mut words {
                *word = apply(self, &[*word])?;
            }
            words.reverse();
            return Ok(Value::Packed(self.concatenate(words, at), layout));
        }
        // Preserve index order; non-associative operators see this exact tree.
        while words.len() > 1 {
            let n = words.len();
            for i in 0..n / 2 {
                words[i] = apply(self, &words[2 * i..2 * i + 2])?;
            }
            if n % 2 != 0 {
                words[n / 2] = words[n - 1];
            }
            words.truncate(n.div_ceil(2));
        }
        if matches!(from.body, LayoutBody::Word(_)) {
            Ok(Value::Hardware(words[0]))
        } else {
            Ok(Value::Packed(words[0], from))
        }
    }
}
