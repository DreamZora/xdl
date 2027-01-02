//! Read a design-independent resource graph. No file names, executable steps
//! or paths to additional inputs come from the device description.
use super::{Device, Edge, Graph, Wire};
use serde::de::{self, MapAccess, Visitor};
use serde::{Deserialize, Deserializer};
use sha2::{Digest, Sha256};
use std::collections::{btree_map::Entry, BTreeMap, HashSet};
use std::fmt;
use std::io::Read;
use std::marker::PhantomData;
use std::path::Path;

// A second assignment must not silently replace the first pin binding.
pub fn unique_pins<'de, D, T>(decoder: D) -> Result<BTreeMap<String, T>, D::Error>
where
    D: Deserializer<'de>,
    T: Deserialize<'de>,
{
    struct Pins<T>(PhantomData<T>);
    impl<'de, T: Deserialize<'de>> Visitor<'de> for Pins<T> {
        type Value = BTreeMap<String, T>;
        fn expecting(&self, f: &mut fmt::Formatter) -> fmt::Result {
            f.write_str("unique pin bindings")
        }
        fn visit_map<A: MapAccess<'de>>(self, mut fields: A) -> Result<Self::Value, A::Error> {
            let mut pins = BTreeMap::new();
            while let Some((name, value)) = fields.next_entry::<String, T>()? {
                match pins.entry(name) {
                    Entry::Vacant(slot) if !slot.key().is_empty() => {
                        slot.insert(value);
                    }
                    slot => {
                        return Err(de::Error::custom(format!(
                            "empty or duplicate pin {:?}",
                            slot.key()
                        )));
                    }
                }
            }
            Ok(pins)
        }
    }
    decoder.deserialize_map(Pins(PhantomData))
}

#[derive(Default)]
struct Cursor {
    records: usize,
    writes: usize,
}

impl Device {
    /// Decode once, before site selection. Bounds apply even to unreachable
    /// switches and sites so a different seed cannot expose invalid indices.
    pub fn read(metadata: &[u8], switches: &[u8]) -> Result<(Self, Graph), String> {
        let device = Self::parse(metadata)?;
        device.check_data(switches)?;
        let graph = device.switches(switches)?;
        Ok((device, graph))
    }

    /// Like `read`, but bind the metadata identity and release the original
    /// bytes before expanding the switches into their in-memory graph.
    pub fn read_package(
        metadata: Vec<u8>,
        switches: &[u8],
    ) -> Result<(Self, Graph, String), String> {
        let (device, id) = Self::package(metadata, switches)?;
        let graph = device.switches(switches)?;
        Ok((device, graph, id))
    }

    /// Validate exactly the same records as `read_package`, but return
    /// their count without materializing a graph for an unused solver.
    pub fn check_package(
        metadata: Vec<u8>,
        switches: &[u8],
    ) -> Result<(Self, usize, String), String> {
        let (device, id) = Self::package(metadata, switches)?;
        let mut cursor = Cursor::default();
        device.scan(switches, true, &mut cursor, |_, _| {}, |_| {})?;
        Ok((device, cursor.records, id))
    }

    /// Decode a compact package without keeping the original switch table
    /// alive alongside the whole graph. Blocks end on record boundaries.
    pub fn read_package_file(
        metadata: Vec<u8>,
        path: &Path,
    ) -> Result<(Self, Graph, String), String> {
        let mut blocks = Vec::new();
        let mut rows = Vec::new();
        let mut writes = 0;
        // Retained blocks compete with millions of small row allocations.
        // Release them in smaller units so heap pages can serve new rows.
        const BLOCK: usize = 64 * 1024;
        let (device, id) = Self::stream::<BLOCK>(metadata, path, |device, bytes, eof| {
            rows.resize(device.wires as usize, 0);
            let used = Self::switch_sizes(bytes, &mut rows, &mut writes);
            if used != 0 || eof {
                // Keep any final partial record for the ordered decoder.
                let tail = if eof {
                    Vec::new()
                } else {
                    bytes.split_off(used)
                };
                blocks.push(std::mem::replace(bytes, tail));
            }
            Ok(())
        })?;
        let graph = device.materialize(rows, writes, blocks)?;
        Ok((device, graph, id))
    }

    /// Validate the same records as read_package_file, reusing one buffer.
    pub fn check_package_file(
        metadata: Vec<u8>,
        path: &Path,
    ) -> Result<(Self, usize, String), String> {
        let mut cursor = Cursor::default();
        // Counting reuses one buffer; favour fewer reads.
        const BLOCK: usize = 4 * 1024 * 1024;
        let (device, id) = Self::stream::<BLOCK>(metadata, path, |device, bytes, eof| {
            let used = device.scan(bytes, eof, &mut cursor, |_, _| {}, |_| {})?;
            bytes.drain(..used);
            Ok(())
        })?;
        Ok((device, cursor.records, id))
    }

    // Read errors precede metadata errors, then integrity, sites and records.
    // Defer reporting until EOF, hashing even the suffix after a bad record.
    fn stream<const BLOCK: usize>(
        metadata: Vec<u8>,
        path: &Path,
        mut consume: impl FnMut(&Self, &mut Vec<u8>, bool) -> Result<(), String>,
    ) -> Result<(Self, String), String> {
        let io_error = |e: std::io::Error| format!("{}: {e}", path.display());
        let mut file = std::fs::File::open(path).map_err(io_error)?;
        let device = match Self::parse(&metadata) {
            Ok(device) => device,
            Err(error) => {
                std::io::copy(&mut file, &mut std::io::sink()).map_err(io_error)?;
                return Err(error);
            }
        };
        let id = crate::dump::hex(Sha256::digest(&metadata));
        drop(metadata);
        let mut status = device.validate();
        let mut hash = Sha256::new();
        let mut bytes = Vec::new();
        loop {
            // Grow only with actual input, never with an untrusted count.
            let start = bytes.len();
            bytes.reserve(BLOCK);
            let n = file
                .by_ref()
                .take(BLOCK as u64)
                .read_to_end(&mut bytes)
                .map_err(io_error)?;
            hash.update(&bytes[start..]);
            let eof = n < BLOCK;
            if status.is_ok() {
                status = consume(&device, &mut bytes, eof);
            } else {
                bytes.clear();
            }
            if eof {
                break;
            }
        }
        device.check_identity(crate::dump::hex(hash.finalize()))?;
        status?;
        Ok((device, id))
    }

    fn package(metadata: Vec<u8>, switches: &[u8]) -> Result<(Self, String), String> {
        let device = Self::parse(&metadata)?;
        let id = crate::dump::hex(Sha256::digest(&metadata));
        drop(metadata);
        device.check_data(switches)?;
        Ok((device, id))
    }

    fn parse(metadata: &[u8]) -> Result<Self, String> {
        serde_json::from_slice(metadata).map_err(|e| format!("device.json: {e}"))
    }

    fn check_data(&self, switches: &[u8]) -> Result<(), String> {
        self.check_identity(crate::dump::hex(Sha256::digest(switches)))?;
        self.validate()
    }

    fn check_identity(&self, identity: String) -> Result<(), String> {
        if self.switches_sha256 != identity {
            return Err("switches.bin: integrity mismatch with device.json".into());
        }
        Ok(())
    }

    fn validate(&self) -> Result<(), String> {
        if !matches!(self.schema, 1 | 2)
            || self.part.trim().is_empty()
            || self.package.trim().is_empty()
            || self.revision.trim().is_empty()
            || self.sites.is_empty()
        {
            return Err(
                "expected schema 1 or 2, part, package, revision and physical sites".into(),
            );
        }
        if self.schema == 1 && !(2..=8).contains(&self.lut_inputs) {
            return Err("schema 1 requires 2..8 LUT inputs".into());
        }
        // Storage budgets cover indexing, configuration and encoding scratch.
        if self.bits == 0
            || self.bits > 128 * 1024 * 1024
            || self.wires == 0
            || self.wires > 16 * 1024 * 1024
        {
            return Err("empty device or resource graph exceeds allocation budget".into());
        }
        if self.ones.iter().any(|&addr| addr >= self.bits) {
            return Err("initial bit outside configuration memory".into());
        }
        let mut names = HashSet::with_capacity(self.sites.len());
        // Two bits per physical address, one for each write polarity. Clear
        // only the words touched by this site; most modes span very few.
        let mut fields = vec![0u64; (self.bits as usize).div_ceil(32)];
        let mut touched = Vec::new();
        let mut last_mode: Option<&super::Site> = None;
        for site in &self.sites {
            if site.name.is_empty()
                || !names.insert(&site.name)
                || site.kind.is_empty()
                || site.resources.is_empty()
                || site.pins.is_empty()
                || site.pad.as_ref().is_some_and(String::is_empty)
                || site.x.unsigned_abs() > 1_000_000
                || site.y.unsigned_abs() > 1_000_000
            {
                return Err(format!("invalid or duplicate site {:?}", site.name));
            }
            if site.pins.values().any(|&pin| pin >= self.wires)
                || site
                    .writes
                    .iter()
                    .chain(site.params.iter().flatten())
                    .any(|v| v >> 1 >= self.bits)
            {
                return Err(format!(
                    "{}: wire or configuration address out of range",
                    site.name
                ));
            }
            // Adjacent alternatives often share a mode. Reuse only its
            // structural check; actual wires and fields are site-specific.
            if self.schema == 2
                && !last_mode.is_some_and(|prior| {
                    site.kind == prior.kind
                        && site.params.len() == prior.params.len()
                        && site.pins.len() == prior.pins.len()
                        && site.pins.keys().eq(prior.pins.keys())
                })
            {
                check_compact_mode(site)?;
                last_mode = Some(site);
            }
            if self.schema == 1
                && site.kind == "lut"
                && site.params.len() != 1usize << self.lut_inputs
                || site.params.iter().any(Vec::is_empty)
            {
                return Err(format!("{}: incomplete parameter mapping", site.name));
            }
            // Validate field independence before looking at this design's
            // values. Equal truth entries can otherwise hide an aliased bit.
            let mut mark = |write: u32, fixed: bool| {
                let word = (write >> 6) as usize;
                let field = &mut fields[word];
                if *field == 0 {
                    touched.push(word);
                }
                // Identical fixed writes may repeat. Parameter bits must
                // never share an address, even when both polarities agree.
                let conflict = if fixed {
                    1u64 << ((write & 63) ^ 1)
                } else {
                    3u64 << (write & 62)
                };
                let valid = *field & conflict == 0;
                *field |= 1u64 << (write & 63);
                valid
            };
            for &write in &site.writes {
                if !mark(write, true) {
                    return Err(format!(
                        "{}: contradictory fixed bit {}",
                        site.name,
                        write >> 1
                    ));
                }
            }
            for &write in site.params.iter().flatten() {
                if !mark(write, false) {
                    return Err(format!(
                        "{}: aliased parameter bit {}",
                        site.name,
                        write >> 1
                    ));
                }
            }
            for word in touched.drain(..) {
                fields[word] = 0;
            }
        }
        Ok(())
    }

    // Count complete records by source so even interleaved rows allocate
    // once. This pass only sizes buffers; the decoder reports all errors in
    // file order, including bad writes before later truncated records.
    fn switch_sizes(bytes: &[u8], rows: &mut [usize], writes: &mut usize) -> usize {
        let (mut words, suffix) = bytes.as_chunks::<4>();
        while let Some((header, rest)) = words.split_first_chunk::<4>() {
            let from = Wire::from_le_bytes(header[0]) as usize;
            let count = u32::from_le_bytes(header[3]) as usize;
            let Some(tail) = rest.get(count..) else {
                break;
            };
            if let Some(row) = rows.get_mut(from) {
                *row += 1;
                *writes += count;
            }
            words = tail;
        }
        bytes.len() - suffix.len() - words.len() * 4
    }

    fn switches(&self, bytes: &[u8]) -> Result<Graph, String> {
        let mut rows = vec![0; self.wires as usize];
        let mut total = 0;
        Self::switch_sizes(bytes, &mut rows, &mut total);
        self.materialize(rows, total, [bytes])
    }

    fn materialize(
        &self,
        rows: Vec<usize>,
        total: usize,
        blocks: impl IntoIterator<Item = impl AsRef<[u8]>>,
    ) -> Result<Graph, String> {
        let mut edges = vec![Vec::new(); self.wires as usize];
        let mut writes = Vec::with_capacity(total);
        let mut cursor = Cursor::default();
        for block in blocks {
            self.scan(
                block.as_ref(),
                true,
                &mut cursor,
                |from, edge| {
                    let row = &mut edges[from];
                    if row.is_empty() {
                        row.reserve_exact(rows[from]);
                    }
                    row.push(edge);
                },
                |v| writes.push(v),
            )?;
        }
        Ok(Graph { edges, writes })
    }

    // Retain file order even when source rows are interleaved. The count-only
    // consumer must still reject out-of-range writes and unaddressable starts.
    fn scan(
        &self,
        mut bytes: &[u8],
        eof: bool,
        cursor: &mut Cursor,
        mut edge: impl FnMut(usize, Edge),
        mut write: impl FnMut(u32),
    ) -> Result<usize, String> {
        let len = bytes.len();
        while !bytes.is_empty() {
            let Some((header, rest)) = bytes.split_first_chunk::<16>() else {
                if !eof {
                    break;
                }
                return Err("switches.bin: truncated switch header".into());
            };
            let word = |at| Wire::from_le_bytes(header[at..at + 4].try_into().unwrap());
            let (from, to, flags, count) = (word(0), word(4), word(8), word(12));
            if from >= self.wires || to >= self.wires || from == to {
                return Err(format!("switches.bin: invalid wire {from} -> {to}"));
            }
            if count as usize > rest.len() / 4 {
                if !eof {
                    break;
                }
                return Err("switches.bin: truncated configuration".into());
            }
            let (settings, tail) = rest.split_at(count as usize * 4);
            bytes = tail;
            let start = u32::try_from(cursor.writes).map_err(|_| "too many switch settings")?;
            for chunk in settings.as_chunks::<4>().0 {
                let v = u32::from_le_bytes(*chunk);
                if v >> 1 >= self.bits {
                    return Err(format!(
                        "switch {from} -> {to}: bit {} out of range",
                        v >> 1
                    ));
                }
                write(v);
            }
            edge(
                from as usize,
                Edge {
                    to,
                    start,
                    count,
                    invert: flags >> 31 != 0,
                    delay_ps: flags & 0x7fff_ffff,
                },
            );
            cursor.records += 1;
            cursor.writes += count as usize;
        }
        Ok(len - bytes.len())
    }
}

// Compact packs put normalized cells next to a separate large switch table.
// Derive address arity from the actual fields, not the legacy chip-wide hint.
fn check_compact_mode(site: &super::Site) -> Result<(), String> {
    if site.kind.starts_with("adder:") {
        if !super::description::adder::Shape::parse(&site.kind).is_some_and(|s| s.validate(site)) {
            return Err(format!("{}: invalid adder signature or pins", site.name));
        }
        return Ok(());
    }
    if site.kind.starts_with("table_tree:") {
        return super::synth::validate_tree(site);
    }
    let registered = super::SAMPLED.contains(&site.kind.as_str());
    let rows = if let Some(table) = site.kind.strip_prefix("truth:") {
        if !site.params.is_empty() || !table.bytes().all(|c| matches!(c, b'0' | b'1')) {
            return Err(format!("{}: invalid fixed function", site.name));
        }
        table.len()
    } else if registered || site.kind == "lut" {
        site.params.len()
    } else {
        return Ok(());
    };
    if !rows.is_power_of_two() {
        return Err(format!("{}: incomplete parameter mapping", site.name));
    }
    let n = rows.ilog2() as usize;
    if site.pins.len() != n + 1 + usize::from(registered)
        || !(0..n).all(|i| site.pins.contains_key(&format!("I{i}")))
        || !site.pins.contains_key(if registered { "Q" } else { "O" })
        || (registered && !site.pins.contains_key("CLK"))
    {
        return Err(format!(
            "{}: incompatible table pins for {rows} rows",
            site.name
        ));
    }
    Ok(())
}
