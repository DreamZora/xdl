//! VCD timestamps are ordinal observation phases, not physical delays.
use super::select::Probe;
use crate::vectors::{Event, Row};
use num_bigint::BigUint;
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::io::{self, BufWriter, Write};
use xumi::sim::{memory::Bits, SignalObserver};

struct Wave<'a, W> {
    out: W,
    probes: &'a [Probe],
    previous: Option<Vec<Bits<BigUint>>>,
    phases: usize,
}

impl<W: Write> Wave<'_, W> {
    fn header(&mut self) -> io::Result<()> {
        writeln!(
            self.out,
            "$comment Xumi logical phase ticks; see companion index $end"
        )?;
        // Emit each instance scope exactly once even when arguments interleave
        // sibling paths. Keep the original IDs and sample order.
        let mut probes: Vec<_> = self.probes.iter().collect();
        probes.sort_by(|a, b| a.instance.split('.').cmp(b.instance.split('.')));
        let mut stack = Vec::new();
        for probe in probes {
            let shared = stack
                .iter()
                .copied()
                .zip(probe.instance.split('.'))
                .take_while(|(a, b)| a == b)
                .count();
            while stack.len() > shared {
                writeln!(self.out, "$upscope $end")?;
                stack.pop();
            }
            for instance in probe.instance.split('.').skip(shared) {
                let escape = if instance.contains('[') { "\\" } else { "" };
                writeln!(self.out, "$scope module {escape}{instance} $end")?;
                stack.push(instance);
            }
            let name = &probe.path[probe.instance.len() + 1..];
            let escape = if name.contains(['.', '[']) { "\\" } else { "" };
            write!(
                self.out,
                "$var wire {} {} {escape}{name}",
                probe.width, probe.id
            )?;
            if probe.width > 1 {
                write!(self.out, " [{}:0]", probe.width - 1)?;
            }
            writeln!(self.out, " $end")?;
        }
        for _ in stack {
            writeln!(self.out, "$upscope $end")?;
        }
        writeln!(self.out, "$enddefinitions $end")
    }

    fn record(&mut self, tick: u64, values: Vec<Bits<BigUint>>) -> io::Result<()> {
        writeln!(self.out, "#{tick}")?;
        for (i, (probe, word)) in self.probes.iter().zip(&values).enumerate() {
            if self.previous.as_ref().is_some_and(|old| old[i] == *word) {
                continue;
            }
            if probe.width > 1 {
                self.out.write_all(b"b")?;
            }
            for bit in (0..probe.width as u64).rev() {
                self.out.write_all(if !word.known.bit(bit) {
                    b"x"
                } else if word.value.bit(bit) {
                    b"1"
                } else {
                    b"0"
                })?;
            }
            if probe.width > 1 {
                self.out.write_all(b" ")?;
            }
            writeln!(self.out, "{}", probe.id)?;
        }
        self.previous = Some(values);
        self.phases += 1;
        Ok(())
    }
}

// Hash the actual write stream, not the source pins or a second rendering.
struct Stream<W> {
    writer: W,
    hash: Sha256,
    bytes: u64,
}

impl<W: Write> Write for Stream<W> {
    fn write(&mut self, bytes: &[u8]) -> io::Result<usize> {
        let n = self.writer.write(bytes)?;
        self.hash.update(&bytes[..n]);
        self.bytes += n as u64;
        Ok(n)
    }
    fn flush(&mut self) -> io::Result<()> {
        self.writer.flush()
    }
}

pub(super) struct Window {
    pub events: bool,
    pub first: usize,
    pub last: usize,
    pub stop_before: bool,
}

impl Window {
    /// Replay only through the selected end, using the exact immutable bytes
    /// that passed validation (or stopped on the first expected mismatch).
    pub fn write(
        &self,
        writer: impl Write,
        observer: &mut SignalObserver<'_>,
        probes: &[Probe],
        text: &str,
    ) -> Result<Value, String> {
        let mut stream = Stream {
            writer,
            hash: Sha256::new(),
            bytes: 0,
        };
        let mut wave = Wave {
            out: BufWriter::with_capacity(65536, &mut stream),
            probes,
            previous: None,
            phases: 0,
        };
        let io_error = |e| format!("E_IO: writing VCD: {e}");
        wave.header().map_err(io_error)?;
        let mut first_tick = None;
        for (i, line) in text.lines().take(self.last).enumerate() {
            let pins = if self.events {
                serde_json::from_str::<Event>(line).map(|e| e.inputs)
            } else {
                serde_json::from_str::<Row>(line).map(|e| e.inputs)
            }
            .map_err(|e| format!("E_VECTOR: {e}"))?;
            let error = |e: xumi::Error| format!("row {}: {}: {}", i + 1, e.code, e.message);
            if i + 1 < self.first {
                observer.advance(&pins.0).map_err(error)?;
                continue;
            }
            let frame = observer.sample(&pins.0).map_err(error)?;
            let tick = i as u64 * 2;
            if let Some(before) = frame.before {
                first_tick.get_or_insert(tick);
                wave.record(tick, before).map_err(io_error)?;
            }
            if i + 1 != self.last || !self.stop_before {
                first_tick.get_or_insert(tick + 1);
                wave.record(tick + 1, frame.after).map_err(io_error)?;
            }
        }
        wave.out.flush().map_err(io_error)?;
        let phases = wave.phases;
        drop(wave);
        Ok(json!({"first":self.first,"last":self.last,"phases":phases,
            "first_tick":first_tick,"last_tick":self.last as u64*2 - if self.stop_before {2} else {1},
            "bytes":stream.bytes,"sha256":crate::commands::mapping::tools::hex(&stream.hash.finalize())}))
    }
}
