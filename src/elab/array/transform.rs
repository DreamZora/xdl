//! Rewire static views and lower a functional update to word muxes. All offsets
//! are in bits; no operation here allocates a port or creates mutable storage.
use super::*;

// Only low bits can address an in-range slot. Even a singleton axis
// compares its one-bit selector against zero.
fn address_bits(bits: usize, count: usize) -> usize {
    bits.min((usize::BITS - (count - 1).leading_zeros()).max(1) as usize)
}

impl Builder {
    fn static_axis(&self, axis: &Expr) -> Result<usize> {
        if matches!(&axis.kind, ExprKind::Number(n) if n.starts_with('-')) {
            return Err(Error::new(
                axis.at,
                "E_RANGE",
                "expected a non-negative array coordinate",
            ));
        }
        Ok(self.natural(axis)?.to_usize().unwrap_or(usize::MAX))
    }

    pub(in crate::elab) fn array_rewire(
        &mut self,
        target: &Expr,
        source: &Expr,
        axes: &[Expr],
        permute: bool,
        at: Span,
    ) -> Result<Value> {
        let layout = self.array_target(target)?;
        let to = self.array(&layout, target.at)?;
        let (value, original) = self.array_source(source)?;
        let from = self.array(&original, source.at)?;
        self.check_axes(&original, from.shape, axes, at)?;
        if from.element != to.element || from.nested != to.nested {
            return Err(Error::new(
                target.at,
                "E_TYPE",
                format!(
                    "{} and {} must have identical element types",
                    layout.name, original.name
                ),
            ));
        }
        let rank = from.shape.len();
        if to.shape.len() > rank || permute && to.shape.len() != rank {
            return Err(Error::new(
                target.at,
                "E_TYPE",
                format!(
                    "cannot {} {:?} to {:?}",
                    if permute { "permute" } else { "slice" },
                    from.shape,
                    to.shape
                ),
            ));
        }

        let mut stride = original.width;
        let strides: Vec<_> = from
            .shape
            .iter()
            .map(|count| {
                stride /= count;
                stride
            })
            .collect();
        let mut base = 0;
        let mut steps = Vec::with_capacity(to.shape.len());
        if permute {
            let mut used = vec![false; rank];
            for (i, axis) in axes.iter().enumerate() {
                let j = self.static_axis(axis)?;
                if j >= rank {
                    return Err(Error::new(
                        axis.at,
                        "E_RANGE",
                        format!("expected a source axis in 0..{rank}"),
                    ));
                }
                if used[j] {
                    return Err(Error::new(
                        axis.at,
                        "E_DUP",
                        format!("source axis {j} occurs twice"),
                    ));
                }
                if from.shape[j] != to.shape[i] {
                    return Err(Error::new(
                        axis.at,
                        "E_TYPE",
                        format!(
                            "output axis {i} has length {}, source axis {j} has length {}",
                            to.shape[i], from.shape[j]
                        ),
                    ));
                }
                used[j] = true;
                steps.push(strides[j]);
            }
        } else {
            // A lower-rank view fixes the omitted leading axes to one index.
            let fixed = rank - to.shape.len();
            for (i, axis) in axes.iter().enumerate() {
                let extent = if i < fixed { 1 } else { to.shape[i - fixed] };
                let count = from.shape[i];
                let start = self.static_axis(axis)?;
                if extent > count || start > count - extent {
                    return Err(Error::new(
                        axis.at,
                        "E_RANGE",
                        format!("slice of length {extent} exceeds axis {i} of length {count}"),
                    ));
                }
                base += start * strides[i];
            }
            steps.extend_from_slice(&strides[fixed..]);
        }

        // Pull a contiguous suffix (often the entire slice) in one operation.
        let mut chunk = to.element.width();
        while steps.last() == Some(&chunk) {
            steps.pop();
            chunk *= to.shape[steps.len()];
        }
        let count = layout.width / chunk;
        self.charge_array(count, at)?;
        let value = self.word_wire("array", value, source.at)?;
        let mut pieces = Vec::with_capacity(count);
        for mut n in (0..count).rev() {
            let mut low = base;
            for (&step, &extent) in steps.iter().zip(to.shape).rev() {
                low += (n % extent) * step;
                n /= extent;
            }
            pieces.push(self.node(at, Type::Uint(chunk), Op::Slice { value, low }));
        }
        Ok(Value::Packed(self.concatenate(pieces, at), layout))
    }

    // A high index bit rules out every write. Test these bits only once,
    // even for a very wide address. Never truncate an oversized selector.
    fn decode_axis(&mut self, id: Id, bits: usize, count: usize, at: Span) -> Result<Vec<Id>> {
        let used = address_bits(bits, count);
        let low = Type::Uint(used);
        let mut valid = None;
        let index = if let Some(high) = self.high_index(id, bits, used, at) {
            let ok = self.node(at, Type::Bit, Op::Not(high));
            valid = Some(self.word_wire("in_range", ok, at)?);
            self.node(at, low, Op::Slice { value: id, low: 0 })
        } else {
            id
        };
        let mut decode = Vec::new();
        for i in 0..count.min(1 << used) {
            let key = self.node(at, low, Op::Const(i.into()));
            let eq = self.node(at, Type::Bit, Op::Binary(Bin::Eq, index, key));
            decode.push(match valid {
                Some(ok) => self.node(at, Type::Bit, Op::Binary(Bin::And, ok, eq)),
                None => eq,
            });
        }
        Ok(decode)
    }

    pub(in crate::elab) fn array_set(
        &mut self,
        source: &Expr,
        indices: &[Expr],
        item: &Expr,
        at: Span,
    ) -> Result<Value> {
        let (value, layout) = self.array_source(source)?;
        let array = self.array(&layout, source.at)?;
        self.check_axes(&layout, array.shape, indices, at)?;

        // Resolve fixed axes once. Decode each dynamic axis independently,
        // enumerating only reachable locations, not the full address space.
        let mut stride = layout.width;
        let mut start = 0;
        let mut reachable = 1;
        let mut dynamic = Vec::new();
        for (i, (&count, arg)) in array.shape.iter().zip(indices).enumerate() {
            stride /= count;
            match self.array_index(&layout, i, count, arg)? {
                Index::Known(index) => start += index * stride,
                Index::Wire { id, bits } => {
                    reachable *= count.min(1 << address_bits(bits, count));
                    dynamic.push((id, bits, count, stride, arg.at));
                }
            }
        }
        self.charge_array(reachable, at)?;
        let mut data = array.operand(self, item)?;
        if reachable > 1 {
            data = self.word_wire("replacement", data, item.at)?;
        }
        let value = self.word_wire("array", value, source.at)?;
        if dynamic.is_empty() && array.element.width() < layout.width {
            let first = self.design.nodes.len();
            // At most three pieces. Keep the original concatenation order,
            // without building a decoder or allocating tiny vectors per lane.
            let low =
                (start > 0).then(|| self.node(at, Type::Uint(start), Op::Slice { value, low: 0 }));
            let end = start + array.element.width();
            let mut result = data;
            if end < layout.width {
                let high = self.node(
                    at,
                    Type::Uint(layout.width - end),
                    Op::Slice { value, low: end },
                );
                result = self.node(
                    at,
                    Type::Uint(layout.width - start),
                    Op::Binary(Bin::Cat, high, data),
                );
            }
            if let Some(bits) = low {
                result = self.node(
                    at,
                    Type::Uint(layout.width),
                    Op::Binary(Bin::Cat, result, bits),
                );
            }
            self.updates.push(combine::Update {
                input: value,
                item: data,
                low: start,
                first,
                result,
            });
            return Ok(Value::Packed(result, layout));
        }
        let mut targets = vec![(start, None)];
        for (id, bits, count, step, pos) in dynamic {
            let decode = self.decode_axis(id, bits, count, pos)?;
            let mut next = Vec::with_capacity(targets.len() * decode.len());
            for (offset, prefix) in targets {
                for (j, &hit) in decode.iter().enumerate() {
                    let select = match prefix {
                        None => hit,
                        Some(prev) => self.node(pos, Type::Bit, Op::Binary(Bin::And, prev, hit)),
                    };
                    next.push((offset + j * step, Some(select)));
                }
            }
            targets = next;
        }

        // Offsets are ordered. Static and unreachable ranges are straight
        // wires. At each possible target a single mux merges old/new bits.
        let mut pieces = Vec::new();
        let mut end = 0;
        for (low, select) in targets {
            if end < low {
                pieces.push(self.node(at, Type::Uint(low - end), Op::Slice { value, low: end }));
            }
            pieces.push(if let Some(hit) = select {
                let old = self.node(at, array.element, Op::Slice { value, low });
                self.node(at, array.element, Op::Mux(hit, data, old))
            } else {
                data
            });
            end = low + array.element.width();
        }
        if end < layout.width {
            pieces.push(self.node(
                at,
                Type::Uint(layout.width - end),
                Op::Slice { value, low: end },
            ));
        }
        pieces.reverse();
        Ok(Value::Packed(self.concatenate(pieces, at), layout))
    }
}
