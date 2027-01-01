//! Preserve xumi-unit-v1's SHA-256 over the pretty JSON array, including
//! the summary and final LF. Never allocate an array or parse a JSONL reply.
use super::{planned_into, Counts, Expectations, Observations, SimulationPlan};
use serde::ser::{Serialize, SerializeSeq, Serializer};
use sha2::{Digest, Sha256};
use std::io::{self, BufWriter, Write};
use xumi::Result;

struct Rows<S>(S);

impl<S: SerializeSeq<Error = serde_json::Error>> Observations for Rows<S> {
    fn observe(&mut self, row: &impl Serialize) {
        self.0.serialize_element(row).expect("JSON trace element");
    }
}

struct DigestWriter(Sha256);

impl Write for DigestWriter {
    fn write(&mut self, bytes: &[u8]) -> io::Result<usize> {
        // A trace contains only ASCII identifiers, integers, null and
        // static metadata, so the project's UTF-16 escape pass is a no-op.
        debug_assert!(bytes.is_ascii() && !bytes.contains(&127));
        self.0.update(bytes);
        Ok(bytes.len())
    }

    fn flush(&mut self) -> io::Result<()> {
        Ok(())
    }
}

pub(crate) fn project_trace(
    plan: &SimulationPlan,
    events: bool,
    text: &str,
) -> Result<(Counts, [u8; 32])> {
    let mut digest = DigestWriter(Sha256::new());
    let mut writer = BufWriter::new(&mut digest);
    let mut serializer = serde_json::Serializer::pretty(&mut writer);
    let mut rows = Rows(serializer.serialize_seq(None).expect("JSON trace array"));
    let counts = planned_into(plan, events, text, &mut rows, Expectations::Check)?;
    rows.0.end().expect("JSON trace array");
    writer.write_all(b"\n").expect("trace LF");
    writer.flush().expect("in-memory trace digest");
    drop(writer);
    Ok((counts, digest.0.finalize().into()))
}
