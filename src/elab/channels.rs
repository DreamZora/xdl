//! Only the three public fields are visible to source expressions. Elaborate
//! their cones from old state first, then bind the user endpoints in lexical
//! order. Thus neither sync block has to be written first.
use super::*;
use crate::ir::{Bin, Memory, ReadMode, ReadPort, ResetMode, WritePort};
use crate::syntax::{Channel, Endpoint, Protocol};

#[derive(Default)]
pub(super) struct Ports<'a> {
    ids: BTreeMap<&'a str, usize>,
    links: Vec<Link<'a>>,
}

struct Link<'a> {
    spec: &'a Channel,
    ready: Id,
    valid: Id,
    state: State,
    send: Option<BindingSite>,
    accept: Option<BindingSite>,
}

struct BindingSite {
    at: Span,
    enable: Id,
    payload: Option<Id>,
}

enum State {
    Bridge {
        req: Id,
        ack: Id,
        seen_req: Id,
    },
    Fifo {
        word: Type,
        depth: usize,
        writer: Pointer,
        reader: Pointer,
    },
}

struct Pointer {
    binary: Id,
    gray: Id,
    address: Id,
}

impl<'a> Ports<'a> {
    pub(super) fn collect(b: &mut Builder, module: &'a Module) -> Result<Self> {
        let mut ports = Self::default();
        // Memory declarations have stable IDs in source order. Private FIFO
        // arrays are appended after them, even when sync blocks are reversed.
        let mut bank = module.blocks.iter().map(|block| block.memories.len()).sum();
        for spec in &module.channels {
            b.declare(&spec.name)?;
            let mut graph = Graph { b, spec };
            let link = graph.declare(bank)?;
            bank += usize::from(matches!(link.state, State::Fifo { .. }));
            ports.ids.insert(&spec.name.text, ports.links.len());
            ports.links.push(link);
        }
        Ok(ports)
    }

    pub(super) fn bind(&mut self, b: &mut Builder, endpoint: &Endpoint) -> Result<()> {
        let name = &endpoint.channel;
        let &i = self.ids.get(name.text.as_str()).ok_or_else(|| {
            Error::new(
                name.at,
                "E_CHANNEL",
                format!("unknown channel {}", name.text),
            )
        })?;
        let link = &mut self.links[i];
        let (owner, slot) = if endpoint.sending {
            (&link.spec.source, &mut link.send)
        } else {
            (&link.spec.destination, &mut link.accept)
        };
        b.check_domain(&name.text, Some(&owner.text), name.at)
            .map_err(|e| e.related(&b.design.source, owner.at))?;
        if let Some(old) = slot {
            return Err(Error::new(
                name.at,
                "E_DUP",
                format!("duplicate endpoint for {}", name.text),
            )
            .related(&b.design.source, old.at));
        }
        let enable = b.operand(&endpoint.enable, Type::Bit)?;
        let payload = match (&endpoint.payload, &link.state, endpoint.sending) {
            (Some(e), State::Fifo { word, .. }, true) => {
                // Check the sender against the same layout the receiver sees.
                let data = Name {
                    text: format!("{}.data", name.text),
                    at: name.at,
                };
                Some(b.destination(&data, e, *word)?)
            }
            (None, State::Fifo { .. }, true) => {
                return Err(Error::new(
                    name.at,
                    "E_SYNTAX",
                    "expected async_fifo payload",
                ))
            }
            (Some(e), _, _) => {
                return Err(Error::new(e.at, "E_SYNTAX", "unexpected channel payload"))
            }
            _ => None,
        };
        *slot = Some(BindingSite {
            at: name.at,
            enable,
            payload,
        });
        Ok(())
    }

    pub(super) fn finish(self, b: &mut Builder) -> Result<()> {
        for link in self.links {
            let spec = link.spec;
            let missing = |port| {
                Error::new(
                    spec.name.at,
                    "E_CHANNEL",
                    format!("missing {port} endpoint for {}", spec.name.text),
                )
            };
            let tx = link.send.ok_or_else(|| missing("send"))?;
            let rx = link.accept.ok_or_else(|| missing("accept"))?;
            let push = b.node(
                tx.at,
                Type::Bit,
                Op::Binary(Bin::And, link.ready, tx.enable),
            );
            let pop = b.node(
                rx.at,
                Type::Bit,
                Op::Binary(Bin::And, link.valid, rx.enable),
            );
            let mut g = Graph { b, spec };
            match link.state {
                State::Bridge { req, ack, seen_req } => {
                    let toggle = g.node(Type::Bit, Op::Not(req));
                    g.update(req, push, toggle);
                    g.update(ack, pop, seen_req);
                }
                State::Fifo {
                    word,
                    depth,
                    writer,
                    reader,
                } => {
                    g.advance(&writer, push);
                    g.advance(&reader, pop);
                    let Protocol::AsyncFifo { width: w, depth: d } = &spec.protocol else {
                        unreachable!()
                    };
                    let memory = Memory {
                        source: g.b.design.source.as_str().into(),
                        name: g.name("slots"),
                        at: spec.name.at,
                        domain: spec.source.text.clone(),
                        width: word.width(),
                        width_at: w.at,
                        depth,
                        depth_at: d.at,
                        init_at: None,
                        image: None,
                        initial: None,
                        read: ReadPort {
                            domain: spec.destination.text.clone(),
                            name: g.name("head"),
                            at: rx.at,
                            mode: ReadMode::Now,
                            address: reader.address,
                            enable: None,
                        },
                        write: Some(WritePort {
                            at: tx.at,
                            address: writer.address,
                            data: tx.payload.expect("checked FIFO send"),
                            enable: push,
                            mask: None,
                        }),
                    };
                    g.b.design.memories.push(memory);
                }
            }
        }
        Ok(())
    }
}

struct Graph<'a, 'm> {
    b: &'a mut Builder,
    spec: &'m Channel,
}

impl<'m> Graph<'_, 'm> {
    fn name(&self, field: &str) -> String {
        format!("{}${field}", self.spec.name.text)
    }

    fn node(&mut self, ty: Type, op: Op) -> Id {
        self.b.node(self.spec.name.at, ty, op)
    }

    fn signal(&mut self, domain: &Name, field: &str, ty: Type, role: Role) -> Result<Id> {
        self.b.owner = Some(domain.text.clone());
        let text = self.name(field);
        self.b.signal(
            &Name {
                text: text.clone(),
                at: self.spec.name.at,
            },
            ty,
            role,
        )?;
        Ok(self.node(ty, Op::Ref(text)))
    }

    fn output(&mut self, domain: &Name, field: &str, bind: Id) -> Result<Id> {
        let ty = self.b.design.nodes[bind].ty;
        let id = self.signal(domain, field, ty, Role::Let { bind })?;
        let alias = format!("{}.{}", self.spec.name.text, field);
        self.b.index.insert(alias, self.b.index[&self.name(field)]);
        Ok(id)
    }

    fn reg(&mut self, domain: &Name, field: &str, ty: Type) -> Result<Id> {
        let zero = self.node(ty, Op::Const(BigUint::zero()));
        self.signal(
            domain,
            field,
            ty,
            Role::Reg {
                reset: Some(zero),
                next: Id::MAX,
            },
        )
    }

    fn sync(&mut self, domain: &Name, field: &str, id: Id) -> Result<Id> {
        let node = &self.b.design.nodes[id];
        let Op::Ref(source) = &node.op else {
            unreachable!()
        };
        self.signal(
            domain,
            field,
            node.ty,
            Role::SyncLevel {
                source: source.clone(),
                source_at: node.at,
            },
        )
    }

    fn update(&mut self, register: Id, enable: Id, value: Id) {
        let node = &self.b.design.nodes[register];
        let Op::Ref(name) = &node.op else {
            unreachable!()
        };
        let index = self.b.index[name];
        let mux = self.node(node.ty, Op::Mux(enable, value, register));
        let Role::Reg { next, .. } = &mut self.b.design.signals[index].role else {
            unreachable!()
        };
        *next = mux;
    }

    fn pointer(&mut self, domain: &Name, prefix: &str, bits: usize) -> Result<Pointer> {
        let binary = self.reg(domain, &format!("{prefix}bin"), Type::Uint(bits))?;
        let gray = self.reg(domain, &format!("{prefix}gray"), Type::Uint(bits))?;
        let address = self.node(
            Type::Uint(bits - 1),
            Op::Slice {
                value: binary,
                low: 0,
            },
        );
        Ok(Pointer {
            binary,
            gray,
            address,
        })
    }

    fn advance(&mut self, pointer: &Pointer, enable: Id) {
        // The combinational encoder and the binary increment use the same
        // old pointer. Only the registered Gray output crosses the clock.
        let ty = self.b.design.nodes[pointer.binary].ty;
        let one = self.node(ty, Op::Const(1u8.into()));
        let increment = self.node(ty, Op::Binary(Bin::AddWrap, pointer.binary, one));
        let high = self.node(
            Type::Uint(ty.width() - 1),
            Op::Slice {
                value: increment,
                low: 1,
            },
        );
        let zero = self.node(Type::Bit, Op::Const(BigUint::zero()));
        let shift = self.node(ty, Op::Binary(Bin::Cat, zero, high));
        let encoded = self.node(ty, Op::Binary(Bin::Xor, increment, shift));
        self.update(pointer.binary, enable, increment);
        self.update(pointer.gray, enable, encoded);
    }

    fn fifo_word(&mut self, width: &Expr) -> Result<Type> {
        // Keep formal T opaque until publish(). Both the memory and the
        // valid-gated data signal must carry the same layout through hierarchy.
        #[cfg(feature = "named-data")]
        if let syntax::ExprKind::Ref(name) = &width.kind {
            if let Some(layout) = self.b.types.get(name).cloned() {
                for field in ["head", "data"] {
                    self.b
                        .design
                        .layouts
                        .insert(self.name(field), layout.clone());
                }
                return Ok(layout.carrier());
            }
        }
        let w = self.b.natural(width)?;
        w.to_usize()
            .filter(|&v| v > 0)
            .map(Type::Uint)
            .ok_or_else(|| {
                Error::new(
                    width.at,
                    "E_CHANNEL",
                    format!("expected positive async_fifo width, got {w}"),
                )
            })
    }

    fn declare(&mut self, bank: usize) -> Result<Link<'m>> {
        let spec = self.spec;
        let src = &spec.source;
        let dst = &spec.destination;
        let domain = |name: &Name| {
            self.b.design.domains.get(&name.text).ok_or_else(|| {
                Error::new(
                    name.at,
                    "E_CHANNEL",
                    format!("unknown domain {}", name.text),
                )
            })
        };
        let (a, b) = (domain(src)?, domain(dst)?);
        if a.clock == b.clock {
            return Err(
                Error::new(dst.at, "E_CHANNEL", "expected two distinct clocks")
                    .related(&self.b.design.source, src.at),
            );
        }
        if a.mode != ResetMode::AsyncSync
            || b.mode != ResetMode::AsyncSync
            || a.reset != b.reset
            || a.active_high != b.active_high
        {
            return Err(Error::new(
                spec.name.at,
                "E_CHANNEL",
                "both endpoints require the same async_sync reset and polarity",
            ));
        }

        let writer = self.signal(src, "writer_up", Type::Bit, Role::Released)?;
        let reader = self.signal(dst, "reader_up", Type::Bit, Role::Released)?;
        let seen_writer = self.sync(dst, "writer_seen", writer)?;
        let seen_reader = self.sync(src, "reader_seen", reader)?;
        let active_tx = self.node(Type::Bit, Op::Binary(Bin::And, writer, seen_reader));
        let active_rx = self.node(Type::Bit, Op::Binary(Bin::And, reader, seen_writer));

        let (state, available, pending) = match &spec.protocol {
            Protocol::EventBridge => {
                let req = self.reg(src, "req", Type::Bit)?;
                let ack = self.reg(dst, "ack", Type::Bit)?;
                let seen_req = self.sync(dst, "req_sync", req)?;
                let seen_ack = self.sync(src, "ack_sync", ack)?;
                let available = self.node(Type::Bit, Op::Binary(Bin::Eq, req, seen_ack));
                let pending = self.node(Type::Bit, Op::Binary(Bin::Ne, seen_req, ack));
                (State::Bridge { req, ack, seen_req }, available, pending)
            }
            Protocol::AsyncFifo { width, depth } => {
                let word = self.fifo_word(width)?;
                let width = word.width();
                let d = self.b.natural(depth)?;
                let depth = d.to_usize().filter(|&v| v >= 2 && v.is_power_of_two() && v.checked_mul(width).is_some())
                    .ok_or_else(|| Error::new(depth.at, "E_CHANNEL", format!("expected power-of-two async_fifo depth >= 2 fitting {width}-bit words, got {d}")))?;
                let bits = (usize::BITS - depth.leading_zeros()) as usize;
                let writer = self.pointer(src, "w", bits)?;
                let reader = self.pointer(dst, "r", bits)?;
                let seen_w = self.sync(dst, "wgray_sync", writer.gray)?;
                let seen_r = self.sync(src, "rgray_sync", reader.gray)?;
                // Full is one lap apart. In Gray this flips the two highest
                // bits, including both bits of a depth-two FIFO.
                let ty = Type::Uint(bits);
                let invert = self.node(ty, Op::Const(BigUint::from(3u8) << (bits - 2)));
                let full = self.node(ty, Op::Binary(Bin::Xor, seen_r, invert));
                let available = self.node(Type::Bit, Op::Binary(Bin::Ne, writer.gray, full));
                let pending = self.node(Type::Bit, Op::Binary(Bin::Ne, reader.gray, seen_w));
                (
                    State::Fifo {
                        word,
                        depth,
                        writer,
                        reader,
                    },
                    available,
                    pending,
                )
            }
        };
        let open = self.node(Type::Bit, Op::Binary(Bin::And, active_tx, available));
        let present = self.node(Type::Bit, Op::Binary(Bin::And, active_rx, pending));
        let ready = self.output(src, "ready", open)?;
        let valid = self.output(dst, "valid", present)?;
        if let State::Fifo { word, .. } = state {
            let head = self.signal(dst, "head", word, Role::Memory { index: bank })?;
            let zero = self.node(word, Op::Const(BigUint::zero()));
            let gated = self.node(word, Op::Mux(valid, head, zero));
            self.output(dst, "data", gated)?;
        }
        Ok(Link {
            spec,
            ready,
            valid,
            state,
            send: None,
            accept: None,
        })
    }
}
