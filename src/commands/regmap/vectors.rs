//! Stream complete before/after samples in declaration order. Vector file size
//! grows quadratically with the register count, but working memory stays linear.
use super::{Access, Table};
use std::io::{self, BufWriter, Write};

#[derive(Clone, Copy)]
enum Step {
    Reset,
    Unaligned,
    Read(usize),
    Wait(usize),
    Write(usize),
}

pub(super) fn write(table: &Table, file: std::fs::File) -> io::Result<()> {
    let mut out = BufWriter::new(file);
    let regs = &table.registers;
    // Live inputs stay high throughout the smoke sequence.
    let mut values: Vec<_> = regs
        .iter()
        .map(|r| {
            if r.access == Access::Ro {
                r.mask
            } else {
                r.reset
            }
        })
        .collect();
    let mut sample = |step| -> io::Result<()> {
        let (target, addr) = match step {
            Step::Reset => (None, 0),
            Step::Unaligned => (None, 1),
            Step::Read(i) | Step::Wait(i) | Step::Write(i) => (Some(i), regs[i].offset),
        };
        let rst = matches!(step, Step::Reset);
        let ready = !matches!(step, Step::Wait(_));
        let wr = matches!(step, Step::Wait(_) | Step::Write(_));
        let ack = !rst && ready;
        let err = ack && target.is_none_or(|i| wr && !regs[i].access.writable());
        let data = match step {
            Step::Wait(i) | Step::Write(i) => regs[i].mask ^ regs[i].reset,
            _ => 0,
        };

        // Names have already been restricted to ASCII snake_case. Keep the
        // legacy JSONL key order, including all hw_ pins before set_ pins.
        write!(
            out,
            r#"{{"inputs":{{"req":{},"rst":{},"wr":{},"addr":{addr},"wdata":{data},"wstrb":{},"ready":{}"#,
            u8::from(!rst),
            u8::from(rst),
            u8::from(wr),
            u8::from(wr),
            u8::from(ready)
        )?;
        for r in regs.iter().filter(|r| r.access == Access::Ro) {
            write!(out, r#","hw_{}":{}"#, r.name, r.mask)?;
        }
        for (i, r) in regs.iter().enumerate().filter(|(_, r)| r.access.has_set()) {
            let set = if !ready && target == Some(i) {
                r.mask
            } else {
                0
            };
            write!(out, r#","set_{}":{set}"#, r.name)?;
        }
        write!(out, "}}")?;
        let mut view = |key: &str, state: &[u32]| -> io::Result<()> {
            let read = match step {
                Step::Read(i) => state[i],
                _ => 0,
            };
            write!(
                out,
                r#","{key}":{{"ack":{},"err":{},"rdata":{read}"#,
                u8::from(ack),
                u8::from(err)
            )?;
            for (r, value) in regs.iter().zip(state) {
                if r.access != Access::Ro {
                    write!(out, r#","q_{}":{value}"#, r.name)?;
                }
            }
            write!(out, "}}")
        };
        if !rst {
            view("before", &values)?;
        }
        // Exercise the low byte only. Event words get a set pulse during
        // the stall without changing the command on the following edge.
        match step {
            Step::Wait(i) => values[i] |= regs[i].mask,
            Step::Write(i) if !err => {
                if regs[i].access == Access::Rw {
                    values[i] = (values[i] & !0xff) | (data & 0xff);
                } else {
                    values[i] &= !(data & 0xff);
                }
            }
            Step::Read(i) if regs[i].access == Access::Rc => values[i] = 0,
            _ => (),
        }
        view("expect", &values)?;
        writeln!(out, "}}")
    };
    sample(Step::Reset)?;
    sample(Step::Unaligned)?;
    for (i, r) in regs.iter().enumerate() {
        sample(Step::Read(i))?;
        if r.access.has_set() {
            sample(Step::Wait(i))?;
        }
        sample(Step::Write(i))?;
        sample(Step::Read(i))?;
        sample(Step::Read(i))?;
    }
    out.flush()
}
