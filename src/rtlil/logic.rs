use super::bits::{self, Logic};
use super::{Sig, Writer};
use crate::ir::{Bin, Node, Op};
use crate::Span;

impl Writer<'_> {
    pub(super) fn node(&mut self, node: &Node, values: &[Sig]) -> Sig {
        let width = node.ty.width();
        let at = node.at;
        match &node.op {
            Op::Ref(s) => return Sig::named(s, width),
            Op::Const(n) => return Sig::constant(n, width),
            _ => (),
        }
        let y = Sig {
            text: format!("$xumi$n{}", values.len()),
            width,
        };
        self.operation(at, &node.op, |id| &values[id], y)
    }

    // Memory control logic uses the same width-preserving lowering as ordinary
    // expressions, with operands local to a port rather than to the module.
    pub(super) fn operation<'s>(
        &mut self,
        at: Span,
        op: &Op,
        value: impl Fn(usize) -> &'s Sig,
        y: Sig,
    ) -> Sig {
        let width = y.width;
        self.internal_wire(&y, at, false);
        match *op {
            Op::Slice { value: id, low } => self.connect(&y, &value(id).select(low, width)),
            Op::Binary(Bin::Cat, a, b) => {
                self.connect(&y, &format!("{{ {} {} }}", value(a).text, value(b).text))
            }
            _ if self.gates => {
                let mut ctx = Gates(self, at);
                let lanes = |i: usize| {
                    (0..value(i).width)
                        .map(|b| value(i).bit(b))
                        .collect::<Vec<_>>()
                };
                let mut result = match *op {
                    Op::Binary(op, a, b) => bits::binary(&mut ctx, op, &lanes(a), &lanes(b)),
                    Op::Not(a) => lanes(a).into_iter().map(|v| ctx.invert(v)).collect(),
                    Op::Mux(s, t, f) => (0..width)
                        .map(|i| {
                            ctx.choose(value(s).text.clone(), value(t).bit(i), value(f).bit(i))
                        })
                        .collect(),
                    _ => unreachable!(),
                };
                debug_assert_eq!(result.len(), width);
                result.reverse();
                self.connect(&y, &format!("{{ {} }}", result.join(" ")));
            }
            Op::Not(a) => {
                self.cell(
                    at,
                    "$not",
                    &[
                        ("A_SIGNED", "0".into()),
                        ("A_WIDTH", width.to_string()),
                        ("Y_WIDTH", width.to_string()),
                    ],
                    &[("A", &value(a).text), ("Y", &y.text)],
                );
            }
            Op::Mux(s, t, f) => {
                self.cell(
                    at,
                    "$mux",
                    &[("WIDTH", width.to_string())],
                    &[
                        ("S", &value(s).text),
                        ("A", &value(f).text),
                        ("B", &value(t).text),
                        ("Y", &y.text),
                    ],
                );
            }
            Op::Binary(op, a, b) => {
                let (a, b) = (value(a), value(b));
                let kind = match op {
                    Bin::AddWide | Bin::AddWrap => "$add",
                    Bin::SubWrap => "$sub",
                    Bin::UMul | Bin::SMul => "$mul",
                    Bin::And => "$and",
                    Bin::Or => "$or",
                    Bin::Xor => "$xor",
                    Bin::Eq => "$eq",
                    Bin::Ne => "$ne",
                    Bin::Lt => "$lt",
                    Bin::Le => "$le",
                    Bin::Gt => "$gt",
                    Bin::Ge => "$ge",
                    Bin::Cat => unreachable!(),
                };
                let signed = if op == Bin::SMul { "1" } else { "0" };
                self.cell(
                    at,
                    kind,
                    &[
                        ("A_SIGNED", signed.into()),
                        ("B_SIGNED", signed.into()),
                        ("A_WIDTH", a.width.to_string()),
                        ("B_WIDTH", b.width.to_string()),
                        ("Y_WIDTH", width.to_string()),
                    ],
                    &[("A", &a.text), ("B", &b.text), ("Y", &y.text)],
                );
            }
            _ => unreachable!(),
        }
        y
    }
}

struct Gates<'b, 'a>(&'b mut Writer<'a>, Span);

impl Gates<'_, '_> {
    fn output(&mut self) -> String {
        let sig = Sig {
            text: format!("$xumi$w{}", self.0.serial),
            width: 1,
        };
        self.0.internal_wire(&sig, self.1, false);
        sig.text
    }
}

impl Logic for Gates<'_, '_> {
    type Bit = String;
    fn zero(&mut self) -> String {
        "1'0".into()
    }
    fn one(&mut self) -> String {
        "1'1".into()
    }
    fn gate(&mut self, op: &'static str, a: String, b: String) -> String {
        let y = self.output();
        self.0
            .cell(self.1, op, &[], &[("A", &a), ("B", &b), ("Y", &y)]);
        y
    }
    fn invert(&mut self, a: String) -> String {
        let y = self.output();
        self.0.cell(self.1, "$_NOT_", &[], &[("A", &a), ("Y", &y)]);
        y
    }
    fn choose(&mut self, s: String, t: String, f: String) -> String {
        let y = self.output();
        self.0.cell(
            self.1,
            "$_MUX_",
            &[],
            &[("S", &s), ("A", &f), ("B", &t), ("Y", &y)],
        );
        y
    }
}

#[cfg(test)]
mod tests {
    use crate::ir::{Bin, Design, Op};
    use crate::{compile, rtl};

    // Build checked signals and nodes independently of the front-end switch.
    // Concatenation has the same operand widths and result shape.
    fn products(a: usize, b: usize) -> Design {
        let text = format!(
            "module P(in a:uint[{a}],in b:uint[{b}],out u:uint[{a}+{b}],out s:uint[{a}+{b}]) {{
                drive u=cat(a,b)
                drive s=cat(a,b)
            }}"
        );
        let mut d = compile("p.xum", &text, &Default::default()).unwrap();
        let mut ops = [Bin::UMul, Bin::SMul].into_iter();
        for node in &mut d.nodes {
            if let Op::Binary(op @ Bin::Cat, ..) = &mut node.op {
                *op = ops.next().unwrap();
            }
        }
        assert!(ops.next().is_none());
        d
    }

    #[test]
    fn word_products_use_exact_operand_widths_and_signs() {
        let d = products(3, 5);
        let il = rtl::emit(&d, "rtlil", true).unwrap();
        let cells: Vec<_> = il.split("cell $mul ").skip(1).collect();
        assert_eq!(cells.len(), 2);
        for (signed, cell) in cells.iter().enumerate() {
            let params = cell.split("  end").next().unwrap();
            for (param, value) in [
                ("A_WIDTH", 3),
                ("B_WIDTH", 5),
                ("Y_WIDTH", 8),
                ("A_SIGNED", signed),
                ("B_SIGNED", signed),
            ] {
                assert!(params.contains(&format!("parameter \\{param} {value}\n")));
            }
        }
        let gates = rtl::emit(&d, "gates", true).unwrap();
        assert!(!gates.contains("cell $mul"));
        assert!(gates.contains("cell $_AND_"));
        assert!(gates.contains("cell $_MUX_"));
    }

    #[test]
    fn product_budget_is_cumulative_and_gate_only() {
        for (size, line) in [(724, 3), (1024, 2), (70000, 2)] {
            let d = products(size, size);
            let err = rtl::emit(&d, "gates", false).unwrap_err();
            assert_eq!(err.code, "E_TARGET");
            assert_eq!(err.at.line, line);
            assert!(err.message.contains("product expansion"));
            assert_eq!(
                rtl::emit(&d, "rtlil", false)
                    .unwrap()
                    .matches("cell $mul ")
                    .count(),
                2
            );
        }
    }
}
