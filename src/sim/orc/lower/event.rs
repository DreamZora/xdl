//! Emit one straight-line settle. Only outputs and values sampled by state
//! have to leave SSA. Widths are fixed by the same graph as the Rust bank.
use super::{Builder, Instruction, Op, Value};
use crate::sim::{storage, Bank, Circuit};

impl Builder {
    fn plane_slot(&mut self, plane: &str, slot: usize, bits: usize) -> String {
        self.emit(format_args!(
            "getelementptr i{bits}, ptr %{plane}, i64 {slot}"
        ))
    }

    fn load_plane(&mut self, plane: &str, slot: usize, bits: usize, width: usize) -> Value {
        let ptr = self.plane_slot(plane, slot, bits);
        let word = self.value(bits, format_args!("load i{bits}, ptr {ptr}, align 8"));
        self.cast(&word, width)
    }

    fn read_port(
        &mut self,
        index: usize,
        memory: &crate::ir::Memory,
        address: Option<(&Value, &Value)>,
        bits: usize,
    ) -> (Value, Value) {
        let port = self.emit(format_args!("getelementptr ptr, ptr %ports, i64 {index}"));
        let base = self.emit(format_args!("load ptr, ptr {port}, align 8"));
        // Clamp before dereferencing, even for a 128-bit address. A known
        // out-of-range read yields zero; any unknown address yields all X.
        let (offset, valid) = if let Some((addr, x)) = address {
            let addr = self.cast(addr, 128);
            let valid = self.value(1, format_args!("icmp ult {addr}, {}", memory.depth));
            let low = self.cast(&addr, 64);
            let safe = self.emit(format_args!("select {valid}, {low}, i64 0"));
            (
                self.emit(format_args!("shl i64 {safe}, 1")),
                Some((valid, x)),
            )
        } else {
            ("0".into(), None)
        };
        let ptr = self.emit(format_args!(
            "getelementptr i{bits}, ptr {base}, i64 {offset}"
        ));
        let known = self.emit(format_args!("getelementptr i{bits}, ptr {ptr}, i64 1"));
        let mut v = self.value(bits, format_args!("load i{bits}, ptr {ptr}, align 8"));
        let known = self.value(bits, format_args!("load i{bits}, ptr {known}, align 8"));
        let mut x = self.value(bits, format_args!("xor {known}, -1"));
        if let Some((valid, addr_x)) = valid {
            let unknown = self.any_bit(addr_x);
            v = self.value(bits, format_args!("select {valid}, {v}, i{bits} 0"));
            x = self.value(bits, format_args!("select {valid}, {x}, i{bits} 0"));
            x = self.value(bits, format_args!("select {unknown}, i{bits} -1, {x}"));
        }
        (self.cast(&v, memory.width), self.cast(&x, memory.width))
    }
}

pub(in crate::sim::orc) fn lower(c: &Circuit<'_>) -> String {
    let bits = match c.bank {
        Bank::U64(_) => 64,
        Bank::U128(_) => 128,
        Bank::Big(_) => unreachable!("checked ORC graph width"),
    };
    let p = &c.program;
    let mut b = Builder::default();
    b.ir.push_str(
        "define void @xumi_replay(ptr noalias readonly %ports, ptr noalias %values, \
         ptr noalias %unknown, i64 %count, i64 %initialized) {\nentry:\n",
    );
    let mut values = vec![Value::default(); p.slots];
    let mut unknown = values.clone();
    for &id in &p.constants {
        let node = &c.design.nodes[id];
        let Op::Const(value) = &node.op else {
            unreachable!()
        };
        let width = node.ty.width();
        values[p.nodes[id]] = Value {
            width,
            name: value.to_string(),
        };
        unknown[p.nodes[id]] = Value {
            width,
            name: "0".into(),
        };
    }
    for (slot, signal) in (p.external..).zip(storage(c.design, true)) {
        values[slot] = b.load_plane("values", slot, bits, signal.ty.width());
        unknown[slot] = b.load_plane("unknown", slot, bits, signal.ty.width());
    }
    for (i, &op) in p.code.iter().enumerate() {
        let (v, x) = match op {
            Instruction::Read(index, address) => {
                let address = address.map(|addr| (&values[addr], &unknown[addr]));
                b.read_port(index, &c.design.memories[index], address, bits)
            }
            _ => (b.eval(op, &values), b.propagate(op, &values, &unknown)),
        };
        values[i] = v;
        unknown[i] = x;
    }
    let export = exports(c);
    for (slot, needed) in export.into_iter().take(p.code.len()).enumerate() {
        if needed {
            for (plane, row) in [("values", &values), ("unknown", &unknown)] {
                let ptr = b.plane_slot(plane, slot, bits);
                let word = b.cast(&row[slot], bits);
                use std::fmt::Write;
                writeln!(b.ir, "  store {word}, ptr {ptr}, align 8").unwrap();
            }
        }
    }
    b.ir.push_str("  ret void\n}\n");
    b.ir
}

// Only sampled operands and observations cross back to the scheduler.
pub(in crate::sim::orc) fn exports(c: &Circuit<'_>) -> Vec<bool> {
    let p = &c.program;
    let mut export = vec![false; p.slots];
    for &(_, slot) in &c.outputs {
        export[slot] = true;
    }
    for signal in &c.design.signals {
        if let crate::ir::Role::Reg { next, reset } = signal.role {
            export[p.nodes[next]] = true;
            if let Some(id) = reset {
                export[p.nodes[id]] = true;
            }
        }
    }
    for m in &c.design.memories {
        export[p.nodes[m.read.address]] = true;
        if let Some(id) = m.read.enable {
            export[p.nodes[id]] = true;
        }
        if let Some(w) = &m.write {
            for id in [w.address, w.data, w.enable].into_iter().chain(w.mask) {
                export[p.nodes[id]] = true;
            }
        }
    }
    export
}
