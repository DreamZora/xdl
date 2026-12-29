//! Stream a single JSON array while counting only complete CLI observations.
//! The rest of the reply follows the array, once the outcome is known.
use serde_json::Value;
use sha2::{Digest, Sha256};
use std::io::{self, BufWriter, Write};

#[derive(Default)]
pub(super) struct Prefix(Sha256);

impl Prefix {
    pub fn hex(&self) -> String {
        super::bundle::hex(&self.0.clone().finalize())
    }
}

impl Write for Prefix {
    fn write(&mut self, bytes: &[u8]) -> io::Result<usize> {
        self.0.update(bytes);
        Ok(bytes.len())
    }

    fn flush(&mut self) -> io::Result<()> {
        Ok(())
    }
}

pub(super) struct Array<W: Write> {
    dest: BufWriter<W>,
    started: bool,
    failed: Option<io::Error>,
    pub prefix: Option<Prefix>,
}

impl<W: Write> Array<W> {
    pub fn new(out: W, capture: bool) -> Self {
        Self {
            dest: BufWriter::with_capacity(64 * 1024, out),
            started: false,
            failed: None,
            prefix: capture.then(Prefix::default),
        }
    }

    fn begin(&mut self) -> io::Result<()> {
        if !self.started {
            self.dest.write_all(b"{\"trace\":[")?;
            self.started = true;
        }
        Ok(())
    }

    pub fn finish(mut self, fields: &Value) -> io::Result<()> {
        if let Some(error) = self.failed {
            // A partial response cannot be repaired by appending a diagnostic.
            return Err(error);
        }
        self.begin()?;
        self.dest.write_all(b"]")?;
        for (name, value) in fields.as_object().expect("object reply") {
            self.dest.write_all(b",")?;
            serde_json::to_writer(&mut self.dest, name)?;
            self.dest.write_all(b":")?;
            serde_json::to_writer(&mut self.dest, value)?;
        }
        self.dest.write_all(b"}")?;
        self.dest.flush()
    }

    fn observation(&mut self, bytes: &[u8]) -> io::Result<usize> {
        let row = bytes
            .strip_suffix(b"\n")
            .ok_or_else(|| io::Error::other("incomplete observation"))?;
        if self.started {
            self.dest.write_all(b",")?;
        } else {
            self.begin()?;
        }
        self.dest.write_all(row)?;
        if let Some(prefix) = &mut self.prefix {
            prefix.write_all(bytes)?;
        }
        Ok(bytes.len())
    }
}

// Trace with a batch of one writes one complete newline-terminated JSON row
// at a time. Only write the comma when the *next* row actually arrives.
impl<W: Write> Write for Array<W> {
    fn write(&mut self, bytes: &[u8]) -> io::Result<usize> {
        if bytes.is_empty() {
            return Ok(0);
        }
        self.observation(bytes).inspect_err(|error| {
            self.failed = Some(io::Error::new(error.kind(), error.to_string()));
        })
    }

    fn flush(&mut self) -> io::Result<()> {
        // Each logical row is now complete. The session flushes the physical
        // buffer at the end of the request, not at every observation.
        Ok(())
    }
}

// Buffered V1 sends fields first. A trace contains only complete rows already
// encoded by the CLI, never user-provided JSON. Capture hashes their original
// newline framing before we join them into the final array.
struct ReplyFormat {
    depth: usize,
    trace: Option<Vec<u8>>,
}

impl serde_json::ser::Formatter for ReplyFormat {
    fn begin_object<W: ?Sized + Write>(&mut self, writer: &mut W) -> io::Result<()> {
        self.depth += 1;
        writer.write_all(b"{")
    }

    fn end_object<W: ?Sized + Write>(&mut self, writer: &mut W) -> io::Result<()> {
        self.depth -= 1;
        if self.depth == 0 {
            if let Some(mut rows) = self.trace.take() {
                writer.write_all(b",\"trace\":[")?;
                if !rows.is_empty() {
                    assert_eq!(rows.pop(), Some(b'\n'));
                    for c in &mut rows {
                        if *c == b'\n' {
                            *c = b',';
                        }
                    }
                    writer.write_all(&rows)?;
                }
                writer.write_all(b"]")?;
            }
        }
        writer.write_all(b"}")
    }
}

pub(super) fn buffered(
    out: &mut impl Write,
    fields: &impl serde::Serialize,
    trace: Option<Vec<u8>>,
) -> io::Result<()> {
    let mut writer = BufWriter::with_capacity(1024, out);
    let format = ReplyFormat { depth: 0, trace };
    fields.serialize(&mut serde_json::Serializer::with_formatter(
        &mut writer,
        format,
    ))?;
    // Transfer the serializer's bytes without flushing stdout's line buffer.
    // The session adds the JSONL terminator, then performs the only flush.
    // An early flush here splits even tiny replies into two pipe writes.
    writer.into_inner().map(|_| ()).map_err(|e| e.into_error())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn buffered_trace_follows_the_outer_object_and_preserves_encoded_rows() {
        let fields = serde_json::json!({"artifacts":{"text":"{\n}","other":[{}]},"ok":true});
        let rows =
            b"{\"after\":{\"q\":340282366920938463463374607431768211456}}\n{\"checked\":1}\n";
        for (trace, suffix) in [
            (None, ""),
            (Some(vec![]), ",\"trace\":[]"),
            (Some(rows.to_vec()), ",\"trace\":[{\"after\":{\"q\":340282366920938463463374607431768211456}},{\"checked\":1}]"),
        ] {
            let mut buf = Vec::new();
            buffered(&mut buf, &fields, trace).unwrap();
            let mut expected = fields.to_string();
            expected.insert_str(expected.len() - 1, suffix);
            assert_eq!(buf, expected.as_bytes());
        }
        let mut short = [0; 12];
        let err = buffered(&mut short.as_mut_slice(), &fields, Some(vec![])).unwrap_err();
        assert_eq!(err.kind(), io::ErrorKind::WriteZero);
    }

    #[test]
    fn short_replies_reach_the_pipe_with_their_terminator() {
        for ok in [false, true] {
            let mut pipe = Vec::new();
            let mut out = io::LineWriter::new(&mut pipe);
            let fields = serde_json::json!({"ok": ok});
            buffered(&mut out, &fields, Some(b"{}\n".to_vec())).unwrap();
            assert!(out.get_ref().is_empty(), "premature write before newline");
            writeln!(out).unwrap();
            out.flush().unwrap();
            assert_eq!(
                out.get_ref().as_slice(),
                format!("{{\"ok\":{ok},\"trace\":[{{}}]}}\n").as_bytes()
            );
        }
    }

    #[test]
    fn a_failed_chunk_cannot_be_completed_as_a_valid_reply() {
        let mut short = [0; 31];
        let mut live = Array::new(short.as_mut_slice(), true);
        live.write_all(b"1\n").unwrap();
        let mut row = vec![b'0'; 65537];
        row.push(b'\n');
        let error = live.write_all(&row).unwrap_err();
        assert_eq!(error.kind(), io::ErrorKind::WriteZero);
        assert_eq!(
            live.prefix.as_ref().unwrap().hex(),
            super::super::bundle::digest(b"1\n")
        );
        let saved = live.finish(&serde_json::json!({"ok": false})).unwrap_err();
        assert_eq!(saved.kind(), error.kind());
        assert_eq!(saved.to_string(), error.to_string());
        assert!(serde_json::from_slice::<Value>(&short).is_err());
    }
}
