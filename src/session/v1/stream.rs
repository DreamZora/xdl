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
    failed: bool,
    pub prefix: Option<Prefix>,
}

impl<W: Write> Array<W> {
    pub fn new(out: W, capture: bool) -> Self {
        Self {
            dest: BufWriter::with_capacity(64 * 1024, out),
            started: false,
            failed: false,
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
        if self.failed {
            // A partial response cannot be repaired by appending a diagnostic.
            return Err(io::Error::other("incomplete session trace"));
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
}

// Trace with a batch of one writes one complete newline-terminated JSON row
// at a time. Only write the comma when the *next* row actually arrives.
impl<W: Write> Write for Array<W> {
    fn write(&mut self, bytes: &[u8]) -> io::Result<usize> {
        if bytes.is_empty() {
            return Ok(0);
        }
        self.failed = true;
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
        self.failed = false;
        Ok(bytes.len())
    }

    fn flush(&mut self) -> io::Result<()> {
        // Each logical row is now complete. The session flushes the physical
        // buffer at the end of the request, not at every observation.
        Ok(())
    }
}
