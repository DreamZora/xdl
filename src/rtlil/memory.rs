//! Independent 1R1W ports. Keep the array read combinational in both
//! representations. The registered read policy belongs to the port outside it.
use super::state::{flag, Clock};
use super::{site, Sig, Writer};
use crate::ir::{Bin, Memory, Op, ReadMode};
use crate::Span;
use num_bigint::BigUint;
use serde_json::json;
use std::fmt::Write;

struct WriteBus<'a> {
    at: Span,
    address: &'a Sig,
    data: &'a Sig,
    // Each bit includes write enable, reset, bounds and mask.
    enables: Sig,
}

impl Writer<'_> {
    pub(super) fn port_op(&mut self, at: Span, op: Op, args: &[&Sig], width: usize) -> Sig {
        let y = Sig {
            text: format!("$xumi$m{}", self.serial),
            width,
        };
        self.operation(at, &op, |id| args[id], y)
    }

    fn binary(&mut self, at: Span, op: Bin, a: &Sig, b: &Sig) -> Sig {
        debug_assert_eq!(a.width, b.width);
        let width = if matches!(op, Bin::Lt | Bin::Eq) {
            1
        } else {
            a.width
        };
        self.port_op(at, Op::Binary(op, 0, 1), &[a, b], width)
    }

    fn mux(&mut self, at: Span, sel: &Sig, high: &Sig, low: &Sig) -> Sig {
        debug_assert_eq!(sel.width, 1);
        debug_assert_eq!(high.width, low.width);
        self.port_op(at, Op::Mux(0, 1, 2), &[sel, high, low], low.width)
    }

    pub(super) fn memory(
        &mut self,
        mem: &Memory,
        nodes: &[Sig],
        clk: &Clock,
        read_clk: &Clock,
        q: &Sig,
    ) {
        let read = &mem.read;
        let ra = &nodes[read.address];
        let zero = Sig::constant(&BigUint::ZERO, mem.width);
        // A full address space cannot represent its depth. Depth one still
        // has a one-bit address and must reject address one.
        let bound =
            (mem.depth < 1usize << ra.width).then(|| Sig::constant(&mem.depth.into(), ra.width));
        let registered = cfg!(feature = "experimental-rtlil-forwarding") && !self.gates;
        let whole_bypass = read.mode == ReadMode::New
            && !self.gates
            && !registered
            && mem.write.as_ref().is_some_and(|w| w.mask.is_none());
        let forwarded;
        let write = if let Some(w) = &mem.write {
            let address = &nodes[w.address];
            let mut running = None;
            let local = clk.reset.as_ref().map(|pin| (pin, clk.high));
            let raw = clk.raw_reset.as_ref().map(|(pin, high)| (pin, *high));
            for (reset, high) in local.into_iter().chain(raw) {
                let rst = Sig {
                    text: reset.clone(),
                    width: 1,
                };
                let active = if high {
                    self.port_op(w.at, Op::Not(0), &[&rst], 1)
                } else {
                    rst
                };
                let we = running.as_ref().unwrap_or(&nodes[w.enable]);
                running = Some(self.binary(w.at, Bin::And, we, &active));
            }
            let we = running.as_ref().unwrap_or(&nodes[w.enable]);
            let in_range = bound.as_ref().map(|limit| {
                let valid = self.binary(w.at, Bin::Lt, address, limit);
                self.binary(w.at, Bin::And, we, &valid)
            });
            let we = in_range.as_ref().unwrap_or(we);
            let full;
            let mask = if let Some(index) = w.mask {
                &nodes[index]
            } else {
                full = Sig {
                    text: format!("{}'{}", mem.width, "1".repeat(mem.width)),
                    width: mem.width,
                };
                &full
            };
            let enables = self.mux(w.at, we, mask, &zero);
            let data = if whole_bypass {
                // Feed exactly the same bus to WR_DATA and the bypass. With
                // we=X the zero arm keeps 0 known but turns 1 into X, as
                // required by the original bitwise merge.
                forwarded = self.mux(w.at, we, &nodes[w.data], &zero);
                &forwarded
            } else {
                &nodes[w.data]
            };
            Some(WriteBus {
                at: w.at,
                address,
                data,
                enables,
            })
        } else {
            None
        };
        let at = read.at;
        let mut clear_invalid = None;
        let mut value = if self.gates {
            self.gate_array(mem, ra, write.as_ref(), clk, &zero)
        } else {
            let raw = self.word_array(mem, ra, write.as_ref(), clk);
            if let Some(limit) = bound {
                let valid = self.binary(at, Bin::Lt, ra, &limit);
                if whole_bypass {
                    clear_invalid = Some(self.port_op(at, Op::Not(0), &[&valid], 1));
                }
                self.mux(at, &valid, &raw, &zero)
            } else {
                raw
            }
        };
        if read.mode == ReadMode::Now {
            self.connect(q, &value.text);
            return;
        }
        let enable = &nodes[read.enable.expect("synchronous read enable")];
        if let (ReadMode::New, Some(bus)) = (read.mode, write) {
            // The addresses can match while the mask changes just part of
            // the word. Preserve uninitialized bits outside the write lanes.
            let same = self.binary(at, Bin::Eq, ra, bus.address);
            if registered {
                // Give the memory one registered consumer. The original hold
                // mux must stay OUTSIDE the merge: with X on re, selecting
                // each operand separately can lose a known result bit.
                let mut sample = |role: &str, input: &Sig, origin: Span| {
                    let reg = Sig::named(&format!("xumi${}$ram${role}", mem.name), input.width);
                    self.internal_wire(&reg, origin, false);
                    self.flop(origin, clk, &reg, input, &BigUint::ZERO);
                    reg
                };
                let word = sample("old_q", &value, at);
                let hit = sample("same_q", &same, at);
                let data = sample("data_q", bus.data, bus.at);
                let lanes = sample("lanes_q", &bus.enables, bus.at);
                let previous = sample("previous_q", q, at);
                let re = sample("re_q", enable, at);
                let merged = self.merge_word(at, &hit, &word, &data, &lanes);
                let result = self.mux(at, &re, &merged, &previous);
                self.connect(q, &result.text);
                return;
            }
            value = if whole_bypass {
                // All lanes have the same qualified enable. A single hit mux
                // lets the mapper absorb the read register into the RAM.
                let we = Sig {
                    text: bus.enables.bit(0),
                    width: 1,
                };
                let hit = self.binary(at, Bin::And, &same, &we);
                // On a matching address the historical AND/OR merge maps
                // Z to X. On a miss raw Z must survive. OR with zero keeps
                // that distinction and folds away in two-state synthesis.
                let old = self.binary(at, Bin::Or, &value, &zero);
                let old = self.mux(at, &same, &old, &value);
                let new = self.binary(at, Bin::Or, bus.data, &zero);
                let bypass = self.mux(at, &hit, &new, &old);
                if let Some(invalid) = &clear_invalid {
                    let clear = self.binary(at, Bin::And, enable, invalid);
                    // A valid write cannot hit an invalid address. Preserve
                    // uncertainty on a potential hit with an unknown write
                    // address, while exposing a constant clear in synthesis.
                    let unknown = self.binary(at, Bin::Xor, &hit, &hit);
                    let empty = self.mux(at, &unknown, &new, &zero);
                    // Keep the original hold mux with its own read enable.
                    // Gating it with valid would suppress unknown addresses
                    // after opt_dff folds the mux into the register enable.
                    let data = self.mux(at, enable, &bypass, q);
                    let next = self.mux(at, &clear, &empty, &data);
                    self.flop(at, read_clk, q, &next, &BigUint::ZERO);
                    return;
                }
                bypass
            } else {
                self.merge_word(at, &same, &value, bus.data, &bus.enables)
            };
        }
        let data = self.mux(at, enable, &value, q);
        self.flop(at, read_clk, q, &data, &BigUint::ZERO);
    }

    fn merge_word(&mut self, at: Span, same: &Sig, word: &Sig, data: &Sig, lanes: &Sig) -> Sig {
        let keep = self.port_op(at, Op::Not(0), &[lanes], word.width);
        let old = self.binary(at, Bin::And, word, &keep);
        let new = self.binary(at, Bin::And, data, lanes);
        let merged = self.binary(at, Bin::Or, &old, &new);
        self.mux(at, same, &merged, word)
    }

    fn word_array(
        &mut self,
        mem: &Memory,
        ra: &Sig,
        write: Option<&WriteBus<'_>>,
        clk: &Clock,
    ) -> Sig {
        let y = Sig {
            text: format!("$xumi$mem{}", self.serial),
            width: mem.width,
        };
        self.internal_wire(&y, mem.read.at, false);
        let width = mem.width;
        let mut init = format!("{}'", width * mem.depth);
        if let Some(words) = &mem.initial {
            // INIT[WIDTH-1:0] is address 0.
            for word in words.iter().rev() {
                write!(init, "{word:0width$b}").unwrap();
            }
        } else {
            init.push('x');
        }
        let unknown = format!("{width}'x");
        let params = [
            ("MEMID", format!("\"\\\\{}\"", mem.name)),
            ("SIZE", mem.depth.to_string()),
            ("WIDTH", width.to_string()),
            ("ABITS", ra.width.to_string()),
            ("OFFSET", "0".into()),
            ("INIT", init),
            ("RD_PORTS", "1".into()),
            ("RD_CLK_ENABLE", flag(false)),
            ("RD_CLK_POLARITY", flag(false)),
            ("RD_ARST_VALUE", unknown.clone()),
            ("RD_SRST_VALUE", unknown.clone()),
            ("RD_INIT_VALUE", unknown),
            ("RD_CE_OVER_SRST", flag(false)),
            ("RD_WIDE_CONTINUATION", flag(false)),
            ("RD_COLLISION_X_MASK", flag(false)),
            ("RD_TRANSPARENCY_MASK", flag(false)),
            ("WR_PORTS", usize::from(write.is_some()).to_string()),
            ("WR_CLK_ENABLE", flag(write.is_some())),
            ("WR_CLK_POLARITY", flag(write.is_some() && clk.rising)),
            ("WR_PRIORITY_MASK", flag(false)),
            ("WR_WIDE_CONTINUATION", flag(false)),
        ];
        let (wa, wd, we, wc) = match write {
            Some(w) => (
                w.address.text.as_str(),
                w.data.text.as_str(),
                w.enables.text.as_str(),
                clk.input.as_str(),
            ),
            None => ("{ }", "{ }", "{ }", "{ }"),
        };
        let pins = [
            ("WR_ADDR", wa),
            ("WR_DATA", wd),
            ("WR_EN", we),
            ("WR_CLK", wc),
            ("RD_ADDR", &ra.text),
            ("RD_CLK", "1'x"),
            ("RD_EN", "1'1"),
            ("RD_ARST", "1'0"),
            ("RD_SRST", "1'0"),
            ("RD_DATA", &y.text),
        ];
        let serial = self.serial;
        let line = self.cell(mem.at, "$mem_v2", &params, &pins);
        if let Some(def) = self.trace.as_deref_mut() {
            let name = format!("$xumi$c{serial}");
            def["memories"][&mem.name]["rtlil"] = json!({"name":name,"line":line});
        }
        y
    }

    fn gate_array(
        &mut self,
        mem: &Memory,
        ra: &Sig,
        write: Option<&WriteBus<'_>>,
        clk: &Clock,
        zero: &Sig,
    ) -> Sig {
        let mut words = Vec::with_capacity(mem.depth);
        let mut sites = Vec::new();
        let kind = if clk.rising {
            "$_DFFE_PP_"
        } else {
            "$_DFFE_NP_"
        };
        for row in 0..mem.depth {
            let name = format!("xumi${}${row}", mem.name);
            let word = Sig::named(&name, mem.width);
            let init = mem
                .initial
                .as_ref()
                .map(|values| Sig::constant(&values[row], mem.width));
            if let (Some(_), Some(v)) = (write, &init) {
                // The array has a power-on image, not a reset assignment.
                self.line(format_args!("  attribute \\init {}", v.text));
            }
            self.internal_wire(&word, mem.at, false);
            if self.trace.is_some() {
                sites.push(site(&name, self.line));
            }
            if let Some(w) = write {
                let key = Sig::constant(&row.into(), ra.width);
                let matched = self.binary(w.at, Bin::Eq, w.address, &key);
                let enable = self.mux(w.at, &matched, &w.enables, zero);
                for bit in 0..mem.width {
                    self.cell(
                        w.at,
                        kind,
                        &[],
                        &[
                            ("C", &clk.input),
                            ("D", &w.data.bit(bit)),
                            ("E", &enable.bit(bit)),
                            ("Q", &word.bit(bit)),
                        ],
                    );
                }
            } else {
                self.connect(&word, &init.expect("ROM image").text);
            }
            words.push(word);
        }
        if let Some(def) = self.trace.as_deref_mut() {
            def["memories"][&mem.name]["gates"]["words"] = sites.into();
        }
        // Missing branches read zero without allocating extra storage words.
        for bit in 0..ra.width {
            let sel = Sig {
                text: ra.bit(bit),
                width: 1,
            };
            words = words
                .chunks(2)
                .map(|pair| self.mux(mem.read.at, &sel, pair.get(1).unwrap_or(zero), &pair[0]))
                .collect();
        }
        debug_assert_eq!(words.len(), 1);
        words.pop().unwrap()
    }
}

#[cfg(test)]
mod tests {
    use crate::{compile, project::Project, rtl};
    use std::collections::BTreeMap;

    const RAM: &str = include_str!("../../examples/storage/ram.xum");

    #[test]
    fn falling_edge_and_no_reset_keep_a_distinct_read_register() {
        let source = "module Ram(in c:clock, in a:uint[3] @d, out q:uint[8] @d) {
            domain d = falling(c) reset none
            sync d {
                ram cells: uint[8] depth 5
                port val = read_new(cells, a, 1)
                write cells(a, 7, 1)
                drive q = val
            }
        }";
        let d = compile("ram", source, &Default::default()).unwrap();
        let words = rtl::emit(&d, "rtlil", false).unwrap();
        assert!(words.contains("parameter \\INIT 40'x\n"));
        assert!(words.contains("parameter \\WR_CLK_POLARITY 1'0\n"));
        assert!(words.contains("parameter \\RD_CLK_ENABLE 1'0\n"));
        assert!(words.contains("cell $dff "));
        let gates = rtl::emit(&d, "gates", false).unwrap();
        assert_eq!(gates.matches("cell $_DFFE_NP_ ").count(), 40);
        assert_eq!(gates.matches("cell $_DFF_N_ ").count(), 8);
        assert!(!gates.contains("attribute \\init"));
    }

    #[test]
    fn rom_and_writable_images_pack_address_zero_in_the_low_bits() {
        let source = "module Image(in c:clock, in a:uint[2] @d, in we:bit @d, out q:uint[3] @d) {
            domain d = rising(c) reset none
            sync d {
                ram data: uint[3] depth 3 init IMG
                port val = read_now(data, a)
                write data(a, 7, we)
                drive q = val
            }
        }";
        for writable in [true, false] {
            let text = if writable {
                source.to_owned()
            } else {
                source
                    .replace("ram data", "rom data")
                    .replace("write data(a, 7, we)", "")
            };
            let b = Project::default()
                .build_with_images(
                    &BTreeMap::from([("image".into(), text)]),
                    "image",
                    &Default::default(),
                    &[],
                    &BTreeMap::from([("IMG".into(), "3\n0\n4\n".into())]),
                )
                .unwrap();
            let words = b.rtl("rtlil", false, false).unwrap();
            assert!(words.contains("parameter \\INIT 9'100000011\n"));
            assert!(words.contains(&format!("parameter \\WR_PORTS {}\n", u8::from(writable))));
            let gates = b.rtl("gates", false, false).unwrap();
            if writable {
                assert_eq!(gates.matches("attribute \\init ").count(), 3);
                assert!(gates.contains("attribute \\init 3'011\n  wire width 3 \\xumi$data$0"));
                assert_eq!(gates.matches("cell $_DFFE_PP_ ").count(), 9);
            } else {
                assert!(!gates.contains("cell $_DFF"));
                assert!(gates.contains("connect \\xumi$data$2 3'100"));
            }
        }
    }

    #[test]
    fn reject_excessive_init_sizes_and_row_decoders_before_expansion() {
        // A narrow, deep RAM fits in compact word RTLIL but a row decoder
        // alone would exceed the gate expansion budget.
        for (depth, compact) in [(1usize << 16, true), (1 << 31, false)] {
            let params = BTreeMap::from([("D".into(), depth.into()), ("W".into(), 1u8.into())]);
            let d = compile("ram", RAM, &params).unwrap();
            let err = rtl::emit(&d, "gates", false).unwrap_err();
            assert_eq!(err.code, "E_TARGET");
            assert_eq!(err.at, d.memories[0].at);
            assert_eq!(rtl::emit(&d, "rtlil", false).is_ok(), compact);
        }
    }
}
