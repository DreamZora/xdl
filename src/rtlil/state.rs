use super::{name, Sig, Writer};
use crate::ir::{Design, Edge, Op, ResetMode, Role};
use crate::Span;
use num_bigint::BigUint;
use std::collections::BTreeMap;

pub(super) struct Clock {
    pub(super) input: String,
    pub(super) rising: bool,
    pub(super) reset: Option<String>,
    pub(super) high: bool,
    // Original asynchronous assertion in addition to the local release.
    pub(super) raw_reset: Option<(String, bool)>,
    asynchronous: bool,
}

fn polarity(high: bool) -> char {
    if high {
        'P'
    } else {
        'N'
    }
}
pub(super) fn flag(high: bool) -> String {
    format!("1'{}", u8::from(high))
}

impl Writer<'_> {
    pub(super) fn flop(&mut self, at: Span, clk: &Clock, q: &Sig, d: &Sig, init: &BigUint) {
        let edge = polarity(clk.rising);
        if self.gates {
            for i in 0..q.width {
                let (bit, data) = (q.bit(i), d.bit(i));
                let mut pins = vec![("C", clk.input.as_str()), ("D", data.as_str())];
                let kind = if let Some(reset) = &clk.reset {
                    pins.push(("R", reset));
                    let prefix = if clk.asynchronous { "DFF" } else { "SDFF" };
                    format!(
                        "$_{prefix}_{edge}{}{}_",
                        polarity(clk.high),
                        u8::from(init.bit(i as u64))
                    )
                } else {
                    format!("$_DFF_{edge}_")
                };
                pins.push(("Q", &bit));
                self.cell(at, &kind, &[], &pins);
            }
        } else {
            let mut params = vec![
                ("WIDTH", q.width.to_string()),
                ("CLK_POLARITY", flag(clk.rising)),
            ];
            let mut pins = vec![("CLK", clk.input.as_str()), ("D", d.text.as_str())];
            let kind = if let Some(reset) = &clk.reset {
                let (kind, pin, pol, value) = if clk.asynchronous {
                    ("$adff", "ARST", "ARST_POLARITY", "ARST_VALUE")
                } else {
                    ("$sdff", "SRST", "SRST_POLARITY", "SRST_VALUE")
                };
                params.push((pol, flag(clk.high)));
                params.push((value, Sig::constant(init, q.width).text));
                pins.push((pin, reset));
                kind
            } else {
                "$dff"
            };
            pins.push(("Q", &q.text));
            self.cell(at, kind, &params, &pins);
        }
    }

    fn clocks(&mut self, d: &Design) -> BTreeMap<String, Clock> {
        let mut clocks = BTreeMap::new();
        let releases = crate::rtl::rendered_releases(d);
        for (key, domain) in &d.domains {
            let mut clk = Clock {
                input: name(&domain.clock),
                rising: domain.edge == Edge::Rising,
                reset: domain.reset.as_deref().map(name),
                high: domain.active_high,
                raw_reset: None,
                asynchronous: domain.mode != ResetMode::Sync,
            };
            if releases.contains(key) {
                // Both stages assert immediately. Shift zero in on release.
                let at = domain.at;
                let chain = Sig::named(&format!("xumi${key}$release"), 2);
                let reset = Sig::named(&format!("xumi${key}$reset"), 1);
                self.internal_wire(&chain, at, true);
                self.internal_wire(&reset, at, false);
                if self.gates {
                    for i in 0..2 {
                        let q = Sig {
                            text: chain.bit(i),
                            width: 1,
                        };
                        let data = Sig {
                            text: if i == 0 { "1'0".into() } else { chain.bit(0) },
                            width: 1,
                        };
                        self.flop(at, &clk, &q, &data, &BigUint::from(1u8));
                    }
                } else {
                    let data = Sig {
                        text: format!("{{ {} 1'0 }}", chain.bit(0)),
                        width: 2,
                    };
                    self.flop(at, &clk, &chain, &data, &BigUint::from(3u8));
                }
                self.connect(&reset, &chain.bit(1));
            }
            if domain.mode == ResetMode::AsyncSync {
                clk.raw_reset = Some((clk.reset.expect("async_sync reset"), clk.high));
                clk.reset = Some(name(&format!("xumi${key}$reset")));
                clk.high = true;
            }
            clocks.insert(key.clone(), clk);
        }
        clocks
    }

    pub(super) fn drivers(&mut self, d: &Design, nodes: &[Sig]) {
        let clocks = self.clocks(d);
        // Synthesized child reset pins may reference these release wires.
        self.instances(d, nodes);
        let zero = BigUint::default();
        for s in &d.signals {
            let q = Sig::named(&s.name, s.ty.width());
            let clock = || &clocks[s.domain.as_ref().expect("checked domain")];
            let start = self.line + 1 + usize::from(self.path.is_some());
            let mut fields = &[][..];
            match &s.role {
                Role::Input | Role::InstanceOutput => continue,
                Role::Released => {
                    let reset = Sig {
                        text: clock().reset.clone().expect("release signal has reset"),
                        width: 1,
                    };
                    let up = self.port_op(s.at, Op::Not(0), &[&reset], 1);
                    self.connect(&q, &up.text);
                    continue;
                }
                Role::Memory { index } => {
                    // A combinational result may be consumed in a different
                    // domain. Only the array owner clocks the write port.
                    let memory = &d.memories[*index];
                    self.memory(
                        memory,
                        nodes,
                        &clocks[&memory.domain],
                        &clocks[&memory.read.domain],
                        &q,
                    );
                    continue;
                }
                Role::Let { bind } => self.connect(&q, &nodes[*bind].text),
                Role::Output { drive } => {
                    if let Some(latch) = &d.latch {
                        let gate = name(&latch.gate);
                        let data = &nodes[*drive];
                        if self.gates {
                            let kind = format!("$_DLATCH_{}_", polarity(latch.high));
                            for i in 0..q.width {
                                self.cell(
                                    s.at,
                                    &kind,
                                    &[],
                                    &[("E", &gate), ("D", &data.bit(i)), ("Q", &q.bit(i))],
                                );
                            }
                        } else {
                            self.cell(
                                s.at,
                                "$dlatch",
                                &[
                                    ("WIDTH", q.width.to_string()),
                                    ("EN_POLARITY", flag(latch.high)),
                                ],
                                &[("EN", &gate), ("D", &data.text), ("Q", &q.text)],
                            );
                        }
                        fields = &["follow"];
                    } else {
                        self.connect(&q, &nodes[*drive].text);
                    }
                }
                Role::Reg { reset, next } => {
                    let init = if let Some(id) = reset {
                        fields = &["next", "reset"];
                        let Op::Const(v) = &d.nodes[*id].op else {
                            unreachable!("checked reset literal")
                        };
                        v
                    } else {
                        fields = &["next"];
                        &zero
                    };
                    self.flop(s.at, clock(), &q, &nodes[*next], init);
                }
                Role::SyncLevel { source, source_at } => {
                    let first = Sig::named(&format!("xumi${}$meta", s.name), q.width);
                    self.internal_wire(&first, s.at, true);
                    self.flop(
                        *source_at,
                        clock(),
                        &first,
                        &Sig::named(source, q.width),
                        &zero,
                    );
                    self.flop(s.at, clock(), &q, &first, &zero);
                    continue;
                }
            }
            let target = self.target();
            if let Some(def) = self.trace.as_deref_mut() {
                let drivers = &mut def["signals"][&s.name]["drivers"];
                if fields.is_empty() {
                    let field = if matches!(s.role, Role::Let { .. }) {
                        "bind"
                    } else {
                        "drive"
                    };
                    drivers[field][target] = serde_json::json!({"line":self.line});
                } else {
                    for &field in fields {
                        drivers[field][target] =
                            serde_json::json!({"line":start,"end_line":self.line});
                    }
                }
            }
        }
    }
}
