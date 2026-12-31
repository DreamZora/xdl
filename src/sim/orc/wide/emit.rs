//! Specialize each operation and every span at compile time. Wordwise logic
//! uses LLVM loops, including the X plane; carries, products and realignment
//! use bounded native loops instead of legalizing a gigantic LLVM scalar.
use super::{runtime, Slot};
use crate::sim::plan::Instruction::{self, *};
use std::fmt::Write;

pub(super) fn compile(code: &[Instruction], slots: &[Slot], track: bool) -> String {
    let mut ir = String::from("define void @xumi_replay(ptr noalias readonly %banks, ptr noalias %values, ptr noalias %unknown, i64 %count, i64 %init) {\nentry:\n");
    for (i, slot) in slots.iter().enumerate() {
        for (prefix, plane) in [("v", "values"), ("x", "unknown")]
            .into_iter()
            .take(1 + usize::from(track))
        {
            writeln!(
                ir,
                "  %{prefix}{i} = getelementptr i64, ptr %{plane}, i64 {}",
                slot.offset
            )
            .unwrap();
        }
    }
    let mut b = Emitter {
        slots,
        track,
        ir,
        next: 0,
    };
    for (dst, &op) in code.iter().enumerate() {
        b.lower(dst, op);
    }
    b.ir.push_str("  ret void\n}\n");
    b.ir
}

struct Emitter<'a> {
    slots: &'a [Slot],
    track: bool,
    ir: String,
    next: usize,
}

impl Emitter<'_> {
    fn value(&mut self, expr: impl std::fmt::Display) -> String {
        let name = format!("%t{}", self.next);
        self.next += 1;
        writeln!(self.ir, "  {name} = {expr}").unwrap();
        name
    }

    fn binary(&mut self, f: runtime::Binary, plane: &str, d: usize, a: usize, b: usize) {
        writeln!(self.ir, "  call void inttoptr (i64 {} to ptr)(ptr %{plane}{d}, ptr %{plane}{a}, ptr %{plane}{b}, i64 {}, i64 {}, i64 {})",
            f as usize,self.slots[d].bits,self.slots[a].bits,self.slots[b].bits).unwrap();
    }

    fn mask(&self, slot: usize) -> String {
        if self.track {
            format!("%x{slot}")
        } else {
            "null".into()
        }
    }

    fn lower(&mut self, d: usize, op: Instruction) {
        let width = self.slots[d].bits;
        match op {
            Read(index, address) => {
                // The memory address type is the minimum unsigned width
                // for the checked bank depth, and fits the host index.
                let (addr, x) = match address {
                    Some(a) => {
                        assert!(self.slots[a].bits <= 64);
                        let address = self.value(format_args!("load i64, ptr %v{a}, align 8"));
                        let mask = if self.track {
                            self.value(format_args!("load i64, ptr %x{a}, align 8"))
                        } else {
                            "0".into()
                        };
                        (address, mask)
                    }
                    None => ("0".into(), "0".into()),
                };
                let mask = self.mask(d);
                writeln!(self.ir,"  call void inttoptr (i64 {} to ptr)(ptr %banks, i64 {index}, i64 {addr}, i64 {x}, ptr %v{d}, ptr {mask}, i64 {width})",
                    runtime::read as *const () as usize).unwrap();
            }
            AddWrap(a, b, _)
            | AddWide(a, b, _)
            | SubWrap(a, b, _)
            | UMul(a, b, _)
            | SMul(a, b, ..)
            | Cat(a, b, _) => {
                let f: runtime::Binary = match op {
                    AddWrap(..) | AddWide(..) => runtime::add,
                    SubWrap(..) => runtime::sub,
                    UMul(..) => runtime::umul,
                    SMul(..) => runtime::smul,
                    Cat(..) => runtime::cat,
                    _ => unreachable!(),
                };
                self.binary(f, "v", d, a, b);
                if self.track {
                    let f = if matches!(op, Cat(..)) {
                        runtime::cat
                    } else {
                        runtime::arithmetic_mask
                    };
                    self.binary(f, "x", d, a, b);
                }
            }
            Slice(a, low, _) => {
                for p in ["v", "x"].into_iter().take(1 + usize::from(self.track)) {
                    writeln!(self.ir,"  call void inttoptr (i64 {} to ptr)(ptr %{p}{d}, ptr %{p}{a}, i64 {width}, i64 {}, i64 {low})",
                        runtime::extract as *const () as usize, self.slots[a].bits).unwrap();
                }
            }
            Eq(a, b) | Ne(a, b) | Lt(a, b) | Le(a, b) | Gt(a, b) | Ge(a, b) => {
                let pred = match op {
                    Eq(..) => "eq",
                    Ne(..) => "ne",
                    Lt(..) => "ult",
                    Le(..) => "ule",
                    Gt(..) => "ugt",
                    Ge(..) => "uge",
                    _ => unreachable!(),
                };
                let (x, y, n) = (self.mask(a), self.mask(b), self.slots[a].len());
                let pair = self.value(format_args!("call i64 inttoptr (i64 {} to ptr)(ptr %v{a}, ptr %v{b}, ptr {x}, ptr {y}, i64 {n})",
                    runtime::compare as *const () as usize));
                let order = self.value(format_args!("and i64 {pair}, 3"));
                let bit = self.value(format_args!("icmp {pred} i64 {order}, 1"));
                let value = self.value(format_args!("zext i1 {bit} to i64"));
                writeln!(self.ir, "  store i64 {value}, ptr %v{d}, align 8").unwrap();
                if self.track {
                    // Equality is known if even one known bit differs.
                    let mask = if matches!(op, Eq(..) | Ne(..)) { 12 } else { 4 };
                    let flags = self.value(format_args!("and i64 {pair}, {mask}"));
                    let bit = self.value(format_args!("icmp eq i64 {flags}, 4"));
                    let value = self.value(format_args!("zext i1 {bit} to i64"));
                    writeln!(self.ir, "  store i64 {value}, ptr %x{d}, align 8").unwrap();
                }
            }
            Copy(_) | Not(_) | Mux(..) | And(..) | Or(..) | Xor(..) => self.wordwise(d, op),
        }
    }

    fn load(&mut self, p: &str, i: usize, word: &str) -> String {
        let ptr = self.value(format_args!("getelementptr i64, ptr %{p}{i}, i64 {word}"));
        self.value(format_args!("load i64, ptr {ptr}, align 8"))
    }

    fn wordwise(&mut self, d: usize, op: Instruction) {
        let n = self.slots[d].len();
        let word = if n == 1 {
            "0".into()
        } else {
            writeln!(
                self.ir,
                "  br label %begin{d}
begin{d}:
  br label %words{d}
words{d}:
  %i{d} = phi i64 [0, %begin{d}], [%inc{d}, %words{d}]"
            )
            .unwrap();
            format!("%i{d}")
        };
        let (a, b) = match op {
            Copy(a) | Not(a) => (a, None),
            Mux(_, a, b) | And(a, b) | Or(a, b, _) | Xor(a, b) => (a, Some(b)),
            _ => unreachable!(),
        };
        let v = self.load("v", a, &word);
        let other = b.map(|i| self.load("v", i, &word));
        let select = if let Mux(c, ..) = op {
            let control = self.load("v", c, "0");
            Some(self.value(format_args!("icmp ne i64 {control}, 0")))
        } else {
            None
        };
        let value = match op {
            Copy(_) => v.clone(),
            Not(_) => self.value(format_args!("xor i64 {v}, 1")),
            Mux(..) => self.value(format_args!(
                "select i1 {}, i64 {v}, i64 {}",
                select.as_ref().unwrap(),
                other.as_ref().unwrap()
            )),
            And(..) | Or(..) | Xor(..) => {
                let kind = match op {
                    And(..) => "and",
                    Or(..) => "or",
                    _ => "xor",
                };
                self.value(format_args!("{kind} i64 {v}, {}", other.as_ref().unwrap()))
            }
            _ => unreachable!(),
        };
        let ptr = self.value(format_args!("getelementptr i64, ptr %v{d}, i64 {word}"));
        writeln!(self.ir, "  store i64 {value}, ptr {ptr}, align 8").unwrap();
        if self.track {
            let x = self.load("x", a, &word);
            let result = if let Some(b) = b {
                let y = self.load("x", b, &word);
                let w = other.unwrap();
                match op {
                    Mux(c, ..) => {
                        let chosen = self.value(format_args!(
                            "select i1 {}, i64 {x}, i64 {y}",
                            select.unwrap()
                        ));
                        let diff = self.value(format_args!("xor i64 {v}, {w}"));
                        let either = self.value(format_args!("or i64 {x}, {y}"));
                        let merged = self.value(format_args!("or i64 {either}, {diff}"));
                        let unknown = self.load("x", c, "0");
                        let cond = self.value(format_args!("icmp ne i64 {unknown}, 0"));
                        self.value(format_args!("select i1 {cond}, i64 {merged}, i64 {chosen}"))
                    }
                    Xor(..) => self.value(format_args!("or i64 {x}, {y}")),
                    And(..) | Or(..) => {
                        let mut influence = |mask: &str, rhs: &str, rx: &str| {
                            let rhs = if matches!(op, Or(..)) {
                                self.value(format_args!("xor i64 {rhs}, -1"))
                            } else {
                                rhs.into()
                            };
                            let possible = self.value(format_args!("or i64 {rhs}, {rx}"));
                            self.value(format_args!("and i64 {mask}, {possible}"))
                        };
                        let left = influence(&x, &w, &y);
                        let right = influence(&y, &v, &x);
                        self.value(format_args!("or i64 {left}, {right}"))
                    }
                    _ => unreachable!(),
                }
            } else {
                x
            };
            let ptr = self.value(format_args!("getelementptr i64, ptr %x{d}, i64 {word}"));
            writeln!(self.ir, "  store i64 {result}, ptr {ptr}, align 8").unwrap();
        }
        if n != 1 {
            writeln!(
                self.ir,
                "  %inc{d} = add i64 {word}, 1
  %more{d} = icmp ult i64 %inc{d}, {n}
  br i1 %more{d}, label %words{d}, label %done{d}
done{d}:"
            )
            .unwrap();
        }
    }
}
