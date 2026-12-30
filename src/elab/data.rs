//! Keep the logical layout until a checked operation explicitly discards it.
//! Stable per-signal metadata also crosses specialization/cache boundaries.
use super::expr::Value;
use super::*;
use crate::ir::{Bin, Field, Layout, LayoutBody, SharedLayout};
use crate::syntax::ExprKind;

pub(super) fn need_pack(at: Span, layout: &Layout) -> Error {
    if matches!(layout.body, LayoutBody::Parameter(_)) {
        return Error::new(
            at,
            "E_TYPE",
            format!(
                "{} is opaque; inspect its representation in the caller",
                layout.name
            ),
        );
    }
    Error::new(
        at,
        "E_TYPE",
        format!(
            "{} is a named value, use pack to obtain uint[{}]",
            layout.name, layout.width
        ),
    )
}

// Distinct modules may declare the same name with different layouts. Report
// only the first differing declaration, not every field shifted by that edit.
pub(super) fn layout_detail(left: &Layout, right: &Layout) -> String {
    fn field_type(field: &Field) -> String {
        match (&field.nested, field.ty) {
            (Some(layout), _) => layout.name.clone(),
            (None, Type::Uint(w)) => format!("uint[{w}]"),
            (None, Type::Sint(w)) => format!("sint[{w}]"),
            (None, Type::Bit) => "bit".into(),
            (None, Type::Clock) => "clock".into(),
            (None, Type::Reset) => "reset".into(),
        }
    }

    fn difference(path: &str, left: &Layout, right: &Layout) -> String {
        match (&left.body, &right.body) {
            (LayoutBody::Enum(a), LayoutBody::Enum(b)) => {
                for (i, (x, y)) in a.iter().zip(b).enumerate() {
                    if x != y {
                        return format!("{path} code {i} ({x} vs {y})");
                    }
                }
                format!("{path} variant count ({} vs {})", a.len(), b.len())
            }
            (LayoutBody::Struct(a), LayoutBody::Struct(b)) => {
                for (i, (x, y)) in a.iter().zip(b).enumerate() {
                    if x.name != y.name {
                        return format!("{path} field {} ({} vs {})", i + 1, x.name, y.name);
                    }
                    if x.ty != y.ty || x.nested != y.nested {
                        if let (Some(l), Some(r)) = (&x.nested, &y.nested) {
                            if l.name == r.name {
                                return difference(&format!("{path}.{}", x.name), l, r);
                            }
                        }
                        return format!(
                            "{path}.{} ({} vs {})",
                            x.name,
                            field_type(x),
                            field_type(y)
                        );
                    }
                }
                format!("{path} field count ({} vs {})", a.len(), b.len())
            }
            (
                LayoutBody::Array {
                    shape: a,
                    element: x,
                    nested: l,
                },
                LayoutBody::Array {
                    shape: b,
                    element: y,
                    nested: r,
                },
            ) => {
                if a == b {
                    if let (Some(l), Some(r)) = (l, r) {
                        if l.name == r.name {
                            return difference(&format!("{path}[]"), l, r);
                        }
                    }
                }
                let element = |ty, inner: &Option<SharedLayout>| {
                    inner
                        .as_ref()
                        .map_or_else(|| format!("{ty:?}"), |v| v.name.clone())
                };
                format!(
                    "{path} ({a:?} of {} vs {b:?} of {})",
                    element(x, l),
                    element(y, r)
                )
            }
            (LayoutBody::Array { .. }, _) | (_, LayoutBody::Array { .. }) => {
                format!("{path} (array and non-array)")
            }
            (LayoutBody::Parameter(_), _) | (_, LayoutBody::Parameter(_)) => {
                format!("{path} (opaque payload)")
            }
            (LayoutBody::Word(_), _) | (_, LayoutBody::Word(_)) => {
                format!("{path} ({:?} vs {:?})", left.carrier(), right.carrier())
            }
            (LayoutBody::Enum(_), _) => format!("{path} (enum vs struct)"),
            (LayoutBody::Struct(_), _) => format!("{path} (struct vs enum)"),
        }
    }

    if left.name != right.name {
        return String::new();
    }
    format!(" at {}", difference(&left.name, left, right))
}

pub(super) fn common(a: &Value, b: &Value, at: Span) -> Result<Option<(Id, Id, SharedLayout)>> {
    match (a, b) {
        (Value::Packed(x, l), Value::Packed(y, r)) if l == r => Ok(Some((*x, *y, l.clone()))),
        (Value::Packed(_, l), Value::Packed(_, r)) => Err(Error::new(
            at,
            "E_TYPE",
            format!(
                "expected two values with the same named layout{}",
                layout_detail(l, r)
            ),
        )),
        (Value::Packed(..), _) | (_, Value::Packed(..)) => Err(Error::new(
            at,
            "E_TYPE",
            "expected two values with the same named layout",
        )),
        _ => Ok(None),
    }
}

// A spelling such as Mode.zero may already designate a nonzero enum code.
// Declaration order, rather than the spelling, always determines that value.
fn type_member(layout: &Layout, label: &str, at: Span) -> Result<BigUint> {
    if let LayoutBody::Enum(fields) = &layout.body {
        fields
            .iter()
            .position(|s| s == label)
            .map(BigUint::from)
            .ok_or_else(|| {
                Error::new(
                    at,
                    "E_FIELD",
                    format!("unknown variant {}.{label}", layout.name),
                )
            })
    } else if label == "zero" {
        Ok(BigUint::ZERO)
    } else {
        Err(Error::new(
            at,
            "E_FIELD",
            format!("{} has only the zero constant", layout.name),
        ))
    }
}

// The generic may move a whole T, but must not manufacture one by inserting
// an untyped bit string into a local wrapper, even several levels down.
fn contains_payload(layout: &Layout) -> bool {
    match &layout.body {
        LayoutBody::Parameter(_) => true,
        LayoutBody::Struct(fields) => fields
            .iter()
            .any(|field| field.nested.as_deref().is_some_and(contains_payload)),
        LayoutBody::Array { nested, .. } => nested.as_deref().is_some_and(contains_payload),
        _ => false,
    }
}

fn array_input<'a>(layout: &Layout, args: &'a [Expr], at: Span) -> Result<&'a Expr> {
    match args {
        [raw] => Ok(raw),
        _ => Err(Error::new(
            at,
            "E_TYPE",
            format!(
                "{} expects one packed uint[{}] argument",
                layout.name, layout.width
            ),
        )),
    }
}

// Check labels before elaborating any argument. Source order never controls
// bit positions. Return references in declaration order, most significant first.
fn arguments<'a>(layout: &Layout, args: &'a [Expr], at: Span) -> Result<Vec<&'a Expr>> {
    let LayoutBody::Struct(fields) = &layout.body else {
        return Err(Error::new(at, "E_TYPE", "use a qualified enum variant"));
    };
    let mut supplied = BTreeMap::new();
    for arg in args {
        if let ExprKind::Call(label, values) = &arg.kind {
            if let (Some(field), [value]) = (label.strip_prefix('='), values.as_slice()) {
                if supplied.insert(field, value).is_some() {
                    return Err(Error::new(
                        arg.at,
                        "E_DUP",
                        format!("duplicate field {field}"),
                    ));
                }
                continue;
            }
        }
        return Err(Error::new(arg.at, "E_FIELD", "expected named fields"));
    }
    let mut ordered = vec![];
    for f in fields {
        let value = supplied.remove(f.name.as_str()).ok_or_else(|| {
            Error::new(
                at,
                "E_FIELD",
                format!("missing field {}.{}", layout.name, f.name),
            )
        })?;
        ordered.push(value);
    }
    if let Some((field, e)) = supplied.first_key_value() {
        return Err(Error::new(
            e.at,
            "E_FIELD",
            format!("unknown field {}.{field}", layout.name),
        ));
    }
    Ok(ordered)
}

impl Builder {
    pub(super) fn declare_type(&mut self, name: &Name) -> Result<()> {
        if matches!(
            name.text.as_str(),
            "pack" | "enum_valid" | "umul" | "smul" | "sar" | "shl" | "shr" | "repeat"
        ) {
            return Err(Error::new(
                name.at,
                "E_DUP",
                "type conflicts with a builtin",
            ));
        }
        self.declare(name)
    }

    pub(super) fn payload(&self, layout: &Layout) -> bool {
        matches!(layout.body, LayoutBody::Parameter(_))
    }

    pub(super) fn layout(&self, name: &Name) -> Result<SharedLayout> {
        self.types.get(&name.text).cloned().ok_or_else(|| {
            Error::new(
                name.at,
                "E_TYPE",
                format!("undeclared or recursive data type {}", name.text),
            )
        })
    }

    pub(super) fn tag(&mut self, name: &Name, ty: &syntax::Type) -> Result<()> {
        if let syntax::Type::Named(t) = ty {
            let layout = self.layout(t)?;
            self.design.layouts.insert(name.text.clone(), layout);
        }
        Ok(())
    }

    pub(super) fn data_types(&mut self, m: &Module) -> Result<()> {
        for decl in &m.data {
            self.data_type(decl)?;
        }
        Ok(())
    }

    pub(super) fn data_type(&mut self, decl: &syntax::DataDecl) -> Result<()> {
        let name = &decl.name;
        self.declare_type(name)?;
        if let Some(array) = &decl.array {
            let element = self.ty(&array.element)?;
            let nested = match &array.element {
                syntax::Type::Named(t) => Some(self.layout(t)?),
                _ => None,
            };
            let depth = nested.as_ref().map_or(1, |n| n.depth + 1);
            let size = nested.as_ref().map_or(1, |n| n.size + 1);
            if depth > 16 || size > 65536 {
                return Err(Error::new(
                    name.at,
                    "E_LIMIT",
                    "nested layout exceeds 16 levels or 65536 fields",
                ));
            }
            let mut width = element.width();
            let mut shape = Vec::with_capacity(array.shape.len());
            for dim in &array.shape {
                let n = self.natural(dim)?;
                if n.is_zero() {
                    return Err(Error::new(
                        dim.at,
                        "E_RANGE",
                        "an array dimension must be positive",
                    ));
                }
                let extent = n.to_usize().unwrap_or(usize::MAX);
                width = width
                    .checked_mul(extent)
                    .filter(|&w| w <= 1 << 20)
                    .ok_or_else(|| {
                        Error::new(dim.at, "E_LIMIT", "packed array exceeds 1048576 bits")
                    })?;
                shape.push(extent);
            }
            self.types.insert(
                name.text.clone(),
                SharedLayout::new(Layout {
                    name: name.text.clone(),
                    width,
                    body: LayoutBody::Array {
                        shape,
                        element,
                        nested,
                    },
                    depth,
                    size,
                }),
            );
            return Ok(());
        }
        let mut names = BTreeMap::new();
        let mut fields = Vec::new();
        let mut width = 0usize;
        let mut depth = 1;
        let mut size = 0;
        for (field, annotation) in &decl.fields {
            if let Some(old) = names.insert(&field.text, field.at) {
                return Err(Error::new(
                    field.at,
                    "E_DUP",
                    format!("duplicate member {}", field.text),
                )
                .related(&self.design.source, old));
            }
            if let Some(annotation) = annotation {
                let ty = self.ty(annotation)?;
                let nested = match annotation {
                    syntax::Type::Named(t) => Some(self.layout(t)?),
                    _ => None,
                };
                if let Some(previous) = &nested {
                    depth = depth.max(1 + previous.depth);
                    size += previous.size;
                }
                size += 1;
                if depth > 16 || size > 65536 {
                    return Err(Error::new(
                        field.at,
                        "E_LIMIT",
                        "nested layout exceeds 16 levels or 65536 fields",
                    ));
                }
                width = width
                    .checked_add(ty.width())
                    .filter(|n| *n <= 1_048_576)
                    .ok_or_else(|| {
                        Error::new(field.at, "E_LIMIT", "packed layout exceeds 1048576 bits")
                    })?;
                fields.push(Field {
                    name: field.text.clone(),
                    ty,
                    low: width,
                    nested,
                });
            }
        }
        let body = if fields.is_empty() {
            width = (usize::BITS - (decl.fields.len() - 1).leading_zeros()).max(1) as usize;
            LayoutBody::Enum(decl.fields.iter().map(|(n, _)| n.text.clone()).collect())
        } else {
            for f in &mut fields {
                f.low = width - f.low;
            }
            LayoutBody::Struct(fields)
        };
        self.types.insert(
            name.text.clone(),
            SharedLayout::new(Layout {
                name: name.text.clone(),
                width,
                body,
                depth,
                size,
            }),
        );
        Ok(())
    }

    pub(super) fn infer_layout(&mut self, name: &Name, v: Value) -> Value {
        if let Value::Packed(id, layout) = v {
            self.design.layouts.insert(name.text.clone(), layout);
            Value::Hardware(id)
        } else {
            v
        }
    }

    pub(super) fn packed_operand(&mut self, e: &Expr, expected: &Layout) -> Result<Id> {
        match self.expr(e, None)? {
            Value::Packed(id, layout) if layout.as_ref() == expected => Ok(id),
            Value::Packed(_, actual) => Err(Error::new(
                e.at,
                "E_TYPE",
                format!(
                    "expected {} with matching layout, got {}{}",
                    expected.name,
                    actual.name,
                    layout_detail(expected, &actual)
                ),
            )),
            _ => Err(Error::new(
                e.at,
                "E_TYPE",
                format!("expected {} instead of a raw value", expected.name),
            )),
        }
    }

    pub(super) fn packed_init(&self, e: &Expr, layout: &Layout) -> Result<BigUint> {
        if let ExprKind::Ref(path) = &e.kind {
            if let Some((name, label)) = path.split_once('.') {
                if name == layout.name {
                    return type_member(layout, label, e.at);
                }
            }
        }
        if self.payload(layout) {
            let formal = layout.name.as_str();
            return Err(Error::new(
                e.at,
                "E_TYPE",
                format!("use {formal}.zero for the payload reset value"),
            ));
        }
        #[cfg(feature = "static-generate")]
        if let ExprKind::Call(name, args) = &e.kind {
            if name == "array_of" && !self.callables.contains(name) {
                return self.array_init(layout, args, e.at);
            }
        }
        match (&layout.body, &e.kind) {
            (LayoutBody::Array { .. }, ExprKind::Call(name, args)) if *name == layout.name => {
                let raw = array_input(layout, args, e.at)?;
                return self.constant_bits(raw, Type::Uint(layout.width));
            }
            (LayoutBody::Struct(fields), ExprKind::Call(name, values)) if *name == layout.name => {
                let mut bits = BigUint::ZERO;
                for (field, arg) in fields.iter().zip(arguments(layout, values, e.at)?) {
                    let value = if let Some(nested) = &field.nested {
                        self.packed_init(arg, nested)?
                    } else if matches!(field.ty, Type::Sint(_)) {
                        self.constant_bits(arg, field.ty)?
                    } else {
                        self.natural(arg)?
                    };
                    if value.bits() > field.ty.width() as u64 {
                        return Err(Error::new(
                            arg.at,
                            "E_RANGE",
                            format!("reset value too wide for {}", field.name),
                        ));
                    }
                    bits = (bits << field.ty.width()) | value;
                }
                return Ok(bits);
            }
            _ => (),
        }
        Err(Error::new(
            e.at,
            "E_TYPE",
            format!("expected a constant {} reset value", layout.name),
        ))
    }

    // The IR uses physical names such as "u.a_item". Source paths use
    // "u.a.item". Resolve via the signal index, never by splitting underscores.
    pub(super) fn signal_layout(&self, name: &str) -> Option<&SharedLayout> {
        let key = if name.contains('.') {
            &self.design.signals[*self.index.get(name)?].name
        } else {
            name
        };
        self.design.layouts.get(key)
    }

    pub(super) fn data_reference(&mut self, path: &str, at: Span) -> Result<Option<Value>> {
        if let Some((name, label)) = path.split_once('.') {
            if let Some(layout) = self.types.get(name).cloned() {
                let bits = type_member(&layout, label, at)?;
                let id = self.node(at, layout.carrier(), Op::Const(bits));
                return Ok(Some(Value::Packed(id, layout)));
            }
        }
        // Instance outputs have one more path component than local signals.
        let mut prefix = path;
        loop {
            if let Some(layout) = self.signal_layout(prefix).cloned() {
                let id = self.reference(prefix, at)?;
                return self
                    .fields(Value::Packed(id, layout), &path[prefix.len()..], path, at)
                    .map(Some);
            }
            let Some((short, _)) = prefix.rsplit_once('.') else {
                break;
            };
            prefix = short;
        }
        Ok(None)
    }

    pub(super) fn fields(
        &mut self,
        mut value: Value,
        suffix: &str,
        path: &str,
        at: Span,
    ) -> Result<Value> {
        for field in suffix.split('.').skip(1) {
            let missing = || Error::new(at, "E_FIELD", format!("unknown field {field} in {path}"));
            let Value::Packed(id, layout) = value else {
                return Err(missing());
            };
            if self.payload(&layout) {
                return Err(Error::new(
                    at,
                    "E_FIELD",
                    "payload fields are private to the caller",
                ));
            }
            let LayoutBody::Struct(fields) = &layout.body else {
                return Err(missing());
            };
            let f = fields
                .iter()
                .find(|f| f.name == field)
                .ok_or_else(missing)?;
            let id = self.node(
                at,
                f.ty,
                Op::Slice {
                    value: id,
                    low: f.low,
                },
            );
            value = match &f.nested {
                Some(t) => Value::Packed(id, t.clone()),
                None => Value::Hardware(id),
            };
        }
        Ok(value)
    }

    pub(super) fn unpack_record(&mut self, target: &Expr, raw: &Expr) -> Result<Value> {
        let ExprKind::Ref(name) = &target.kind else {
            return Err(Error::new(
                target.at,
                "E_TYPE",
                "unpack expects a record type name",
            ));
        };
        let layout = self.layout(&Name {
            text: name.clone(),
            at: target.at,
        })?;
        if !matches!(layout.body, LayoutBody::Struct(_)) || contains_payload(&layout) {
            return Err(Error::new(
                target.at,
                "E_TYPE",
                if matches!(layout.body, LayoutBody::Array { .. }) && !contains_payload(&layout) {
                    format!("unpack requires a concrete record, got {name}; use {name}(word) for an array or bit_at(word, index) for one bit")
                } else {
                    format!("unpack requires a concrete record, got {name}")
                },
            ));
        }
        // A representation view cannot supply implicit literal sizing, a
        // sign conversion, or enum validation. Reuse the actual node and mask.
        let bits = self.expr(raw, None)?;
        if !matches!(bits, Value::Hardware(_) | Value::Packed(..)) {
            return Err(Error::new(
                raw.at,
                "E_TYPE",
                format!(
                    "unpack expects a typed uint[{}] word for {name}",
                    layout.width
                ),
            ));
        }
        let id = self.fit(bits, Type::Uint(layout.width), raw.at)?;
        Ok(Value::Packed(id, layout))
    }

    pub(super) fn construct(
        &mut self,
        layout: &SharedLayout,
        args: &[Expr],
        at: Span,
    ) -> Result<Value> {
        if self.payload(layout) {
            return Err(Error::new(
                at,
                "E_TYPE",
                "cannot construct an opaque payload from fields",
            ));
        }
        if matches!(layout.body, LayoutBody::Array { .. }) {
            let raw = array_input(layout, args, at)?;
            let id = self.operand(raw, Type::Uint(layout.width))?;
            return Ok(Value::Packed(id, layout.clone()));
        }
        let ordered = arguments(layout, args, at)?;
        let LayoutBody::Struct(fields) = &layout.body else {
            unreachable!()
        };
        let mut pieces = Vec::with_capacity(fields.len());
        for (f, arg) in fields.iter().zip(ordered) {
            let id = if let Some(inner) = &f.nested {
                self.packed_operand(arg, inner)?
            } else {
                self.operand(arg, f.ty)?
            };
            pieces.push(id);
        }
        let id = self.concatenate(pieces, at);
        Ok(Value::Packed(id, layout.clone()))
    }

    // Inputs are most significant first. Pair adjacent words to avoid a
    // linear-depth concatenation chain in both records and array expressions.
    pub(super) fn concatenate(&mut self, mut pieces: Vec<Id>, at: Span) -> Id {
        while pieces.len() > 1 {
            pieces = pieces
                .chunks(2)
                .map(|pair| {
                    let a = pair[0];
                    let Some(&b) = pair.get(1) else {
                        return a;
                    };
                    let width = self.design.nodes[a].ty.width() + self.design.nodes[b].ty.width();
                    self.node(at, Type::Uint(width), Op::Binary(Bin::Cat, a, b))
                })
                .collect();
        }
        let mut id = pieces[0];
        if !matches!(self.design.nodes[id].ty, Type::Uint(_)) {
            id = self.node(
                at,
                Type::Uint(self.design.nodes[id].ty.width()),
                Op::Slice { value: id, low: 0 },
            );
        }
        id
    }

    pub(super) fn pack_data(&mut self, x: &Expr, at: Span, valid: bool) -> Result<Id> {
        let Value::Packed(id, layout) = self.expr(x, None)? else {
            return Err(Error::new(x.at, "E_TYPE", "expected named data"));
        };
        #[cfg(feature = "pure-functions")]
        self.functions.require_concrete(&layout.name, x.at)?;
        if !valid {
            return Ok(if matches!(layout.carrier(), Type::Uint(_)) {
                id
            } else {
                self.node(
                    at,
                    Type::Uint(layout.width),
                    Op::Slice { value: id, low: 0 },
                )
            });
        }
        if self.payload(&layout) {
            return Err(Error::new(
                x.at,
                "E_TYPE",
                "a generic payload need not be an enum",
            ));
        }
        let LayoutBody::Enum(labels) = &layout.body else {
            return Err(Error::new(x.at, "E_TYPE", "enum_valid requires an enum"));
        };
        if labels
            .len()
            .checked_shr(layout.width as u32)
            .is_some_and(|n| n > 0)
        {
            return Ok(self.node(at, Type::Bit, Op::Const(1u8.into())));
        }
        let end = self.node(at, Type::Uint(layout.width), Op::Const(labels.len().into()));
        Ok(self.node(at, Type::Bit, Op::Binary(Bin::Lt, id, end)))
    }
}
