//! Shared expression lowering and the implicit-edge batch loop.
//! Arithmetic wraps at the Xumi width, independent of the ABI buffers.
//! All identifiers are local counters; no source names enter the IR.
use crate::{
    ir::Op,
    sim::{plan::Instruction, Interpreter},
};
use std::fmt::{self, Write};

mod bank;
pub(super) mod event;
mod unknown;
pub(super) use bank::Layout;

#[derive(Clone, Default)]
struct Value {
    width: usize,
    name: String,
}

impl fmt::Display for Value {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "i{} {}", self.width, self.name)
    }
}

#[derive(Default)]
struct Builder {
    ir: String,
    next: usize,
}

impl Builder {
    fn emit(&mut self, expr: fmt::Arguments<'_>) -> String {
        let name = format!("%v{}", self.next);
        self.next += 1;
        writeln!(self.ir, "  {name} = {expr}").unwrap();
        name
    }

    fn value(&mut self, width: usize, expr: fmt::Arguments<'_>) -> Value {
        Value {
            width,
            name: self.emit(expr),
        }
    }

    fn cast(&mut self, v: &Value, width: usize) -> Value {
        if width == v.width {
            return v.clone();
        }
        let op = if width < v.width { "trunc" } else { "zext" };
        self.value(width, format_args!("{op} {v} to i{width}"))
    }

    fn load(&mut self, base: &str, offset: usize, width: usize) -> Value {
        let ptr = self.emit(format_args!("getelementptr i128, ptr {base}, i64 {offset}"));
        let raw = self.value(128, format_args!("load i128, ptr {ptr}, align 8"));
        self.cast(&raw, width)
    }

    fn store(&mut self, base: &str, offset: usize, v: &Value) {
        let ptr = self.emit(format_args!("getelementptr i128, ptr {base}, i64 {offset}"));
        let raw = self.cast(v, 128);
        writeln!(self.ir, "  store {raw}, ptr {ptr}, align 8").unwrap();
    }

    fn eval(&mut self, op: Instruction, slots: &[Value]) -> Value {
        use Instruction::*;
        let mut binary = |op: &str, a: usize, b: usize, width: usize| {
            self.value(width, format_args!("{op} {}, {}", slots[a], slots[b].name))
        };
        match op {
            Read(..) => {
                unreachable!("lowering must bind memory reads before evaluating pure instructions")
            }
            Copy(a) => slots[a].clone(),
            Not(a) => self.value(1, format_args!("xor {}, true", slots[a])),
            Mux(c, a, b) => self.value(
                slots[a].width,
                format_args!("select {}, {}, {}", slots[c], slots[a], slots[b]),
            ),
            Slice(a, low, width) => {
                // The checked slice starts below the source width. Shift
                // at that width, then truncate, including full-width slices.
                let shifted = self.value(slots[a].width, format_args!("lshr {}, {low}", slots[a]));
                self.cast(&shifted, width)
            }
            AddWrap(a, b, w) => binary("add", a, b, w),
            SubWrap(a, b, w) => binary("sub", a, b, w),
            AddWide(a, b, w) => {
                let x = self.cast(&slots[a], w);
                let y = self.cast(&slots[b], w);
                self.value(w, format_args!("add {x}, {}", y.name))
            }
            UMul(a, b, _) | SMul(a, b, ..) => {
                let w = slots[a].width + slots[b].width;
                let extend = if matches!(op, SMul(..)) {
                    "sext"
                } else {
                    "zext"
                };
                let x = self.value(w, format_args!("{extend} {} to i{w}", slots[a]));
                let y = self.value(w, format_args!("{extend} {} to i{w}", slots[b]));
                self.value(w, format_args!("mul {x}, {}", y.name))
            }
            And(a, b) => binary("and", a, b, slots[a].width),
            Or(a, b, w) => binary("or", a, b, w),
            Xor(a, b) => binary("xor", a, b, slots[a].width),
            Eq(a, b) => binary("icmp eq", a, b, 1),
            Ne(a, b) => binary("icmp ne", a, b, 1),
            Lt(a, b) => binary("icmp ult", a, b, 1),
            Le(a, b) => binary("icmp ule", a, b, 1),
            Gt(a, b) => binary("icmp ugt", a, b, 1),
            Ge(a, b) => binary("icmp uge", a, b, 1),
            Cat(a, b, low) => {
                let w = slots[a].width + low;
                let x = self.cast(&slots[a], w);
                let y = self.cast(&slots[b], w);
                let hi = self.value(w, format_args!("shl {x}, {low}"));
                self.value(w, format_args!("or {hi}, {}", y.name))
            }
        }
    }
}

pub(super) fn lower(sim: &Interpreter<'_>) -> (String, Layout) {
    let mut layout = Layout::new(sim);
    let c = &sim.circuit;
    let p = &c.program;
    let mut slots = vec![Value::default(); p.slots];
    for &id in &p.constants {
        let node = &c.design.nodes[id];
        let Op::Const(value) = &node.op else {
            unreachable!()
        };
        slots[p.nodes[id]] = Value {
            width: node.ty.width(),
            name: value.to_string(),
        };
    }
    let mut b = Builder::default();
    b.ir.push_str(
        "define void @xumi_replay(ptr noalias readonly %inputs, ptr noalias %outputs, \
         ptr noalias %state, i64 %count, i64 %initialized) {\nentry:\n",
    );
    // Keep registers in SSA for the original fast path. A fallible kernel
    // also saves them after each commit, so a failed batch can resume at
    // exactly the same edge as the interpreter.
    let mut x = if c.track_bits {
        slots
            .iter()
            .map(|v| Value {
                width: v.width,
                name: "0".into(),
            })
            .collect()
    } else {
        Vec::new()
    };
    for (i, &(slot, initial, _)) in sim.registers.iter().enumerate() {
        slots[slot] = b.load("%state", i, slots[initial].width);
        if c.track_bits {
            x[slot] = b.load("%state", layout.words + i, slots[initial].width);
        }
    }
    b.ir.push_str(
        "  %empty = icmp eq i64 %count, 0
  br i1 %empty, label %done, label %loop
loop:
  %row = phi i64 [ 0, %entry ], [ %inc, %advance ]
",
    );
    for (i, &(slot, _, _)) in sim.registers.iter().enumerate() {
        for (tag, plane) in [("", &mut slots), ("x", &mut x)] {
            if let Some(v) = plane.get_mut(slot) {
                writeln!(
                    b.ir,
                    "  %{tag}reg{i} = phi i{} [ {}, %entry ], [ %{tag}next{i}, %advance ]",
                    v.width, v.name
                )
                .unwrap();
                v.name = format!("%{tag}reg{i}");
            }
        }
    }

    let n = c.outputs.len();
    for (name, stride) in [("inputs", c.inputs.len()), ("outputs", 2 * n)] {
        let offset = b.emit(format_args!("mul i64 %row, {stride}"));
        writeln!(
            b.ir,
            "  %{name}.row = getelementptr i128, ptr %{name}, i64 {offset}"
        )
        .unwrap();
    }
    for (i, &(signal, slot)) in c.inputs.iter().enumerate() {
        slots[slot] = b.load("%inputs.row", i, signal.ty.width());
        if c.track_bits {
            x[slot].width = signal.ty.width();
        }
    }

    let domain = c.design.domains.values().next();
    if domain.is_some() {
        // Even a repeated reset samples the old bank. Only the first reset
        // of a fresh simulation has no before phase.
        layout.settle(&mut b, c, &mut slots, &mut x);
        b.ir.push_str(
            "  %seen = or i64 %row, %initialized
  %before.valid = icmp ne i64 %seen, 0
  br i1 %before.valid, label %before, label %after
before:
",
        );
        layout.observe(&mut b, c, &slots, &x, 0);
    }
    b.ir.push_str("  br label %after\nafter:\n");
    if let Some(domain) = domain {
        let pin = domain.reset.as_ref().expect("validated synchronous reset");
        let &(_, reset) = c
            .inputs
            .iter()
            .find(|(s, _)| &s.name == pin)
            .expect("reset input");
        let capture = if domain.active_high {
            b.value(1, format_args!("xor {}, true", slots[reset]))
        } else {
            slots[reset].clone()
        };
        layout.validate(&mut b, c, &slots, &x, &capture);
        layout.commit(&mut b, c, &slots, &x, &capture);
        // Every next-state root is a checked snapshot of the old bank.
        for (i, &(slot, initial, next)) in sim.registers.iter().enumerate() {
            for (tag, plane, base) in [("", &mut slots, 0), ("x", &mut x, layout.words)] {
                if plane.is_empty() {
                    continue;
                }
                writeln!(
                    b.ir,
                    "  %{tag}next{i} = select {capture}, {}, {}",
                    plane[next], plane[initial]
                )
                .unwrap();
                plane[slot].name = format!("%{tag}next{i}");
                if layout.fallible() {
                    b.store("%state", base + i, &plane[slot]);
                }
            }
        }
    }
    layout.settle(&mut b, c, &mut slots, &mut x);
    layout.observe(&mut b, c, &slots, &x, n);
    b.ir.push_str(
        "  br label %advance
advance:
  %inc = add i64 %row, 1
  %more = icmp ult i64 %inc, %count
  br i1 %more, label %loop, label %save
save:
",
    );
    if !layout.fallible() {
        for (i, &(slot, _, _)) in sim.registers.iter().enumerate() {
            b.store("%state", i, &slots[slot]);
        }
    }
    b.ir.push_str("  br label %done\ndone:\n  ret void\n}\n");
    (b.ir, layout)
}
