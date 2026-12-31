//! Local file URIs, LSP UTF-16 columns and compiler scalar coordinates.
use super::LIMIT;
use serde_json::{json, Value};
use std::{fmt::Write, path::Path};
use xumi::Span;

pub(super) fn absolute(path: &Path) -> Result<String, String> {
    let path = std::path::absolute(path).map_err(|e| e.to_string())?;
    let path = std::fs::canonicalize(&path).unwrap_or(path);
    path.to_str()
        .map(xumi::project::source_path)
        .ok_or_else(|| "expected UTF-8 path".into())
}

pub(super) fn uri(path: &str) -> String {
    let mut encoded = String::from("file://");
    for b in path.bytes() {
        if b.is_ascii_alphanumeric() || b"/-._~".contains(&b) {
            encoded.push(b as char);
        } else {
            write!(encoded, "%{b:02X}").unwrap();
        }
    }
    encoded
}

pub(super) fn path_of(uri: &str) -> Result<String, String> {
    let raw = uri
        .strip_prefix("file://localhost/")
        .or_else(|| uri.strip_prefix("file:///"))
        .ok_or("expected local file URI")?;
    if raw.contains(['?', '#']) || raw.chars().any(char::is_control) {
        return Err("invalid URI".into());
    }
    let mut path = vec![b'/'];
    let mut bytes = raw.bytes();
    while let Some(b) = bytes.next() {
        if b == b'%' {
            let mut digit = || {
                bytes
                    .next()
                    .and_then(|n| (n as char).to_digit(16))
                    .ok_or("invalid URI escape")
            };
            path.push((digit()? * 16 + digit()?) as u8);
        } else {
            path.push(b)
        }
    }
    let path = String::from_utf8(path).map_err(|_| "expected UTF-8 URI")?;
    if path.contains('\0') {
        return Err("invalid URI".into());
    }
    absolute(Path::new(&path))
}

/// Byte offset of a UTF-16 boundary. CRLF is one logical newline.
pub(super) fn offset(text: &str, position: &Value) -> Result<usize, String> {
    let row = position["line"]
        .as_u64()
        .ok_or("expected nonnegative line")? as usize;
    let column = position["character"]
        .as_u64()
        .ok_or("expected nonnegative character")? as usize;
    let line = text.split('\n').nth(row).ok_or("line outside document")?;
    let start = line.as_ptr() as usize - text.as_ptr() as usize;
    let mut units = 0;
    let mut bytes = 0;
    for c in line.trim_end_matches('\r').chars() {
        if units >= column {
            break;
        }
        units += c.len_utf16();
        bytes += c.len_utf8();
    }
    if units != column {
        return Err("position outside line or inside surrogate pair".into());
    }
    Ok(start + bytes)
}

pub(super) fn range(text: &str, at: Span) -> Value {
    let row = at.line.saturating_sub(1);
    let point = |line: usize, character: usize| json!({"line":line,"character":character});
    if let Some(line) = text.split('\n').nth(row) {
        let column = |n: usize| {
            point(
                row,
                line.trim_end_matches('\r')
                    .chars()
                    .take(n.saturating_sub(1))
                    .map(char::len_utf16)
                    .sum(),
            )
        };
        json!({"start":column(at.column),"end":column(at.end_column)})
    } else {
        // Short initialization files can report the first missing word.
        let end = point(
            text.matches('\n').count(),
            text.rsplit('\n').next().unwrap().encode_utf16().count(),
        );
        json!({"start":end,"end":end})
    }
}

#[derive(Clone)]
pub(super) struct Document {
    pub uri: String,
    pub version: i64,
    pub text: String,
}

impl Document {
    pub fn changed(&self, version: i64, changes: &Value) -> Result<Self, String> {
        if version <= self.version {
            return Err("expected newer document version".into());
        }
        let mut next = self.clone();
        next.version = version;
        for change in changes
            .as_array()
            .filter(|items| !items.is_empty())
            .ok_or("expected nonempty contentChanges")?
        {
            let new = change["text"].as_str().ok_or("expected text")?;
            if let Some(span) = change.get("range") {
                let start = offset(&next.text, &span["start"])?;
                let end = offset(&next.text, &span["end"])?;
                let old = next.text.get(start..end).ok_or("reversed range")?;
                if change
                    .get("rangeLength")
                    .is_some_and(|n| n.as_u64() != Some(old.encode_utf16().count() as u64))
                {
                    return Err("rangeLength mismatch".into());
                }
                next.text.replace_range(start..end, new);
            } else {
                next.text = new.into();
            }
            if next.text.len() > LIMIT {
                return Err("document exceeds editor limit".into());
            }
        }
        check_endings(&next.text)?;
        Ok(next)
    }
}

pub(super) fn check_endings(text: &str) -> Result<(), String> {
    if text
        .match_indices('\r')
        .any(|(i, _)| !text[i + 1..].starts_with('\n'))
    {
        Err("use LF or CRLF line endings".into())
    } else {
        Ok(())
    }
}
