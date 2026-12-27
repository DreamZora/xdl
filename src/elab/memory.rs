//! Collect owners up front so cross-domain errors are independent of block
//! order. A port result, like a let, is visible only after its operands.
use super::*;
use crate::ir::{Edge, Memory, ReadPort, ResetMode, WritePort};
use std::sync::Arc;

struct Bank<'a> {
    spec: &'a syntax::Memory,
    domain: &'a str,
    width: usize,
    width_at: Span,
    depth: usize,
    initial: Option<Arc<[BigUint]>>,
    read: Option<ReadPort>,
    write: Option<WritePort>,
}

impl Bank<'_> {
    fn address(&self) -> Type {
        Type::Uint((usize::BITS - (self.depth - 1).leading_zeros()).max(1) as usize)
    }

    fn finish(&mut self, source: &str) -> Result<Memory> {
        let name = &self.spec.name;
        let missing = |port| {
            Error::new(
                name.at,
                "E_RAM",
                format!("missing {port} port for {}", name.text),
            )
        };
        let read = self.read.take().ok_or_else(|| missing("read"))?;
        if self.write.is_none() && !self.spec.read_only {
            return Err(missing("write"));
        }
        Ok(Memory {
            source: Arc::from(source),
            name: name.text.clone(),
            at: name.at,
            width: self.width,
            width_at: self.width_at,
            depth_at: self.spec.depth.at,
            depth: self.depth,
            domain: self.domain.to_owned(),
            init_at: self.spec.image.as_ref().map(|image| image.at),
            image: self.spec.image.as_ref().map(|image| image.text.clone()),
            initial: self.initial.take(),
            read,
            write: self.write.take(),
        })
    }
}

#[derive(Default)]
pub(super) struct Ports<'a> {
    ids: BTreeMap<&'a str, usize>,
    banks: Vec<Bank<'a>>,
}

impl<'a> Ports<'a> {
    pub(super) fn collect(b: &mut Builder, m: &'a Module) -> Result<Self> {
        let mut ports = Self::default();
        for block in &m.blocks {
            b.owner = block.domain.as_ref().map(|d| d.text.clone());
            for spec in &block.memories {
                let owner = block.domain.as_ref().expect("sync block").text.as_str();
                let domain = &b.design.domains[owner];
                let name = &spec.name;
                if domain.edge == Edge::Both || domain.mode == ResetMode::Async {
                    return Err(Error::new(
                        name.at,
                        "E_RAM",
                        "memory requires a single active edge without direct asynchronous reset",
                    )
                    .related(&b.design.source, domain.at));
                }
                b.declare(name)?;
                let (syntax::Type::Uint(expr), Type::Uint(width)) = (&spec.ty, b.ty(&spec.ty)?)
                else {
                    return Err(Error::new(name.at, "E_RAM", "memory words must be uint"));
                };
                let n = b.natural(&spec.depth)?;
                let depth = n
                    .to_usize()
                    .filter(|&d| d > 0 && d.checked_mul(width).is_some())
                    .ok_or_else(|| {
                        Error::new(
                            spec.depth.at,
                            "E_RAM",
                            format!("invalid memory size {n} words of {width} bits"),
                        )
                    })?;
                let initial = match &spec.image {
                    Some(image) => Some(b.load_image(image, width, depth)?),
                    None if spec.read_only => {
                        return Err(Error::new(name.at, "E_IMAGE", "ROM requires an init image"))
                    }
                    None => None,
                };
                ports.ids.insert(&name.text, ports.banks.len());
                ports.banks.push(Bank {
                    spec,
                    domain: owner,
                    width,
                    width_at: expr.at,
                    depth,
                    initial,
                    read: None,
                    write: None,
                });
            }
        }
        Ok(ports)
    }

    fn lookup(&mut self, b: &Builder, name: &Name) -> Result<(usize, &mut Bank<'a>)> {
        let &i = self
            .ids
            .get(name.text.as_str())
            .ok_or_else(|| Error::new(name.at, "E_RAM", format!("unknown memory {}", name.text)))?;
        let bank = &mut self.banks[i];
        b.check_domain(&name.text, Some(bank.domain), name.at)?;
        Ok((i, bank))
    }

    pub(super) fn read(&mut self, b: &mut Builder, port: &syntax::ReadPort) -> Result<()> {
        let (index, bank) = self.lookup(b, &port.memory)?;
        if let Some(prev) = &bank.read {
            return Err(Error::new(
                port.at,
                "E_RAM",
                format!("duplicate read port for {}", port.memory.text),
            )
            .related(&b.design.source, prev.at));
        }
        // An asynchronous read has no output flop to reset. The same
        // local release chain as the writer suppresses writes for two edges.
        let domain = &b.design.domains[bank.domain];
        if domain.mode == ResetMode::AsyncSync && port.mode != crate::ir::ReadMode::Now {
            return Err(Error::new(
                bank.spec.name.at,
                "E_RAM",
                "async_sync storage requires a combinational read_now port",
            )
            .related(&b.design.source, port.at));
        }
        bank.read = Some(ReadPort {
            name: port.name.text.clone(),
            at: port.at,
            mode: port.mode,
            address: b.operand(&port.address, bank.address())?,
            enable: port
                .enable
                .as_ref()
                .map(|e| b.operand(e, Type::Bit))
                .transpose()?,
        });
        b.signal(&port.name, Type::Uint(bank.width), Role::Memory { index })
    }

    pub(super) fn write(&mut self, b: &mut Builder, port: &syntax::WritePort) -> Result<()> {
        let (_, bank) = self.lookup(b, &port.memory)?;
        let name = &port.memory;
        if bank.spec.read_only {
            return Err(
                Error::new(name.at, "E_RAM", format!("cannot write ROM {}", name.text))
                    .related(&b.design.source, bank.spec.name.at),
            );
        }
        if let Some(prev) = &bank.write {
            return Err(Error::new(
                name.at,
                "E_RAM",
                format!("duplicate write port for {}", name.text),
            )
            .related(&b.design.source, prev.at));
        }
        let word = Type::Uint(bank.width);
        bank.write = Some(WritePort {
            at: name.at,
            address: b.operand(&port.address, bank.address())?,
            data: b.operand(&port.data, word)?,
            enable: b.operand(&port.enable, Type::Bit)?,
            mask: port.mask.as_ref().map(|e| b.operand(e, word)).transpose()?,
        });
        Ok(())
    }

    // Each domain has one sync block. Diagnose missing ports before a
    // subsequent equation can obscure the error with an unknown name.
    pub(super) fn finish_block(
        &mut self,
        design: &mut Design,
        block: &syntax::Block,
    ) -> Result<()> {
        for spec in &block.memories {
            let index = self.ids[spec.name.text.as_str()];
            debug_assert_eq!(index, design.memories.len());
            design
                .memories
                .push(self.banks[index].finish(&design.source)?);
        }
        Ok(())
    }
}

impl Builder {
    fn operand(&mut self, expr: &Expr, ty: Type) -> Result<Id> {
        let value = self.expr(expr, Some(ty))?;
        self.fit(value, ty, expr.at)
    }

    fn load_image(&self, name: &Name, width: usize, depth: usize) -> Result<Arc<[BigUint]>> {
        // Bound both the canonical byte stream (including zero padding)
        // and the per-word headers, even for a file made entirely of zeros.
        let bytes = width.div_ceil(8).max(std::mem::size_of::<BigUint>());
        if width > 1 << 20 || depth > (64 << 20) / bytes {
            return Err(Error::new(
                name.at,
                "E_LIMIT",
                "memory image exceeds 1048576-bit words or the 64 MiB image budget",
            ));
        }
        let text = self.images.get(&name.text).ok_or_else(|| {
            Error::new(
                name.at,
                "E_IMAGE",
                format!("missing memory image {}", name.text),
            )
        })?;
        let error = |at, detail: String| {
            let mut err = Error::new(at, "E_IMAGE", format!("image {}: {detail}", name.text))
                .related(&self.design.source, name.at);
            err.source = Some(name.text.clone());
            err
        };
        // Grow with actual data, never reserve a possibly hostile declared depth.
        let mut words = Vec::new();
        let mut line = 0;
        for raw in text.lines() {
            line += 1;
            let raw = raw.split_once("//").map_or(raw, |(word, _)| word);
            let word = raw.trim();
            if word.is_empty() {
                continue;
            }
            let column = 1 + raw.chars().take_while(|c| c.is_whitespace()).count();
            let at = Span {
                line,
                column,
                end_column: column + word.chars().count(),
            };
            if words.len() == depth {
                return Err(error(
                    at,
                    format!("expected {depth} words, found an extra word"),
                ));
            }
            if !word.bytes().all(|b| b.is_ascii_hexdigit()) {
                return Err(error(at, "expected one hexadecimal word".into()));
            }
            let digits = word.trim_start_matches('0');
            let too_wide = || {
                error(
                    at,
                    format!("word {} does not fit uint[{width}]", words.len()),
                )
            };
            if digits.len() > width.div_ceil(4) {
                return Err(too_wide());
            }
            let value = if digits.is_empty() {
                BigUint::ZERO
            } else {
                BigUint::parse_bytes(digits.as_bytes(), 16).expect("checked hexadecimal")
            };
            if value.bits() > width as u64 {
                return Err(too_wide());
            }
            words.push(value);
        }
        if words.len() != depth {
            let eof = Span {
                line: line + 1,
                column: 1,
                end_column: 1,
            };
            return Err(error(
                eof,
                format!("expected {depth} words, got {}", words.len()),
            ));
        }
        Ok(words.into())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const ROM: &str = "module M(in clk:clock, in rst:bit, out q:uint[5]) {
        sync rising(clk) reset high(rst) {
            rom table: uint[5] depth 2 init seed
            port value = read_now(table, 1)
            drive q = value
        }
    }";

    fn compile_image(source: &str, data: &str) -> Result<Design> {
        let m = syntax::parse(source)?;
        let mut b = Builder::start("m.xdl", &m, &BTreeMap::new())?;
        b.images = Arc::new(BTreeMap::from([("seed".into(), data.into())]));
        b.prepare(&m)?;
        Ok(b.finish(&m, "M", &BTreeMap::new())?.0)
    }

    #[test]
    fn image_words_check_width_and_retain_both_locations() {
        let d = compile_image(ROM, "// title\r\n  0001F  // hi\r\n\n 00").unwrap();
        let m = &d.memories[0];
        assert_eq!(m.initial.as_deref().unwrap(), &[31u8.into(), 0u8.into()]);
        assert_eq!(m.image.as_deref(), Some("seed"));
        assert!(m.write.is_none());
        for (text, line) in [
            ("0\n\n", 3),
            ("0\n1\n2", 3),
            ("0\n0xff", 2),
            ("0\n1_0", 2),
            ("0\n1 f", 2),
            ("// title\n0\n 20", 3),
            ("0\n0000100", 2),
        ] {
            let e = compile_image(ROM, text).unwrap_err();
            assert_eq!(e.code, "E_IMAGE");
            assert_eq!(e.source.as_deref(), Some("seed"));
            assert_eq!(e.at.line, line);
            assert_eq!(
                e.context.unwrap().secondary,
                Some(("m.xdl".into(), m.init_at.unwrap()))
            );
        }
    }

    #[test]
    fn image_limits_apply_before_allocating_words() {
        for shape in [
            "uint[1048577] depth 1",
            "uint[5] depth 67108864",
            "uint[1048576] depth 513",
        ] {
            let source = ROM.replace("uint[5] depth 2", shape);
            let e = compile_image(&source, "0").unwrap_err();
            assert_eq!(e.code, "E_LIMIT");
            assert_eq!(e.at.line, 3);
        }
    }

    #[test]
    fn memory_ids_follow_declarations_even_if_ports_are_reversed() {
        let source = ROM
            .replace(
                "port value",
                "ram buf: uint[5] depth 2 init seed
            port saved = read_old(buf, 1, 1)
            port value",
            )
            .replace("drive q", "write buf(0, value, 1) drive q");
        let d = compile_image(&source, "00\n1a").unwrap();
        for signal in &d.signals {
            if let Role::Memory { index } = signal.role {
                assert_eq!(d.memories[index].read.name, signal.name);
            }
        }
        assert!(d.memories[1].write.is_some());
        assert_eq!(d.memories[0].initial, d.memories[1].initial);
        let missing = ROM.replace("port value = read_now(table, 1)", "");
        assert_eq!(compile_image(&missing, "0\n1").unwrap_err().code, "E_RAM");
    }
}
