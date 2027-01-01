//! Decode saved maps without letting a later member overwrite an earlier one.
use serde::de::{Deserialize, Error as _};
use serde_json::{map::Entry, value::RawValue, Error, Map, Result, Value};
use std::collections::BTreeMap;

/// A saved RTL or netlist map awaiting comparison with a fresh build.
/// A JSON array in the input can never impersonate a packed row.
pub struct SavedMap(Value);

impl SavedMap {
    /// Check JSON syntax, duplicate keys and nesting depth. A successful
    /// parse alone does not establish the validity or freshness of a map.
    pub fn parse(text: &str) -> Result<Self> {
        parse(text).map(Self)
    }

    /// Whether the input declares the four-format netlist map.
    pub fn direct(&self) -> bool {
        self.0["format"] == "xumi-netmap-v1"
    }

    /// Consume the saved map and compare its full contents with the build.
    /// This does not read exported files. Only RTL maps support simulation.
    pub fn verify(
        self,
        build: &crate::project::Build,
        comments: bool,
        simulation: bool,
    ) -> crate::Result<()> {
        self.verify_with_outputs(build, comments, simulation, &[])
            .map(drop)
    }

    /// A successful check can also return the exact text used to build the
    /// map. Only gather files which the caller actually intends to compare.
    pub fn verify_with_outputs(
        self,
        build: &crate::project::Build,
        comments: bool,
        simulation: bool,
        targets: &[&str],
    ) -> crate::Result<BTreeMap<String, String>> {
        self.check_targets(build, simulation, targets)?;
        let mut texts = targets
            .iter()
            .map(|target| ((*target).to_owned(), String::new()))
            .collect();
        if self.direct() {
            build.verify_owned_netmap(self.0, comments, &mut texts)?;
        } else {
            build.verify_rtl_outputs(&self.0, comments, simulation, &mut texts)?;
        }
        Ok(texts)
    }

    /// Verify a map and retain its locations and one output for a reverse
    /// lookup. The caller still needs to compare the actual file bytes.
    /// Unlike verify_with_outputs, this materializes generated cell rows.
    pub fn verify_for_lookup(
        self,
        build: &crate::project::Build,
        comments: bool,
        simulation: bool,
        target: &str,
    ) -> crate::Result<(Value, String)> {
        self.check_targets(build, simulation, &[target])?;
        let (map, mut texts) = if self.direct() {
            let generated = build.netmap_with_outputs(comments, &[target])?;
            generated.verify(self)?;
            generated.into_parts()
        } else {
            let mut texts = BTreeMap::from([(target.to_owned(), String::new())]);
            build.verify_rtl_outputs(&self.0, comments, simulation, &mut texts)?;
            (self.0, texts)
        };
        Ok((map, texts.remove(target).expect("requested output")))
    }

    fn check_targets(
        &self,
        build: &crate::project::Build,
        simulation: bool,
        targets: &[&str],
    ) -> crate::Result<()> {
        let direct = self.direct();
        let error = |code, message| {
            let d = &build.root().design;
            let mut err = crate::Error::new(d.at, code, message);
            err.source = Some(d.source.clone());
            err
        };
        if direct && simulation {
            return Err(error("E_TARGET", "--sim-rtl does not apply to netmap"));
        }
        for &target in targets {
            if !(matches!(target, "sv" | "v") || direct && matches!(target, "rtlil" | "gates")) {
                return Err(error(
                    "E_STALE_MAP",
                    "requested file is not covered by this map",
                ));
            }
        }
        Ok(())
    }

    /// Compare against a trusted, unmodified netmap just generated from
    /// this build, not a second external document. See verify() when no
    /// such map is available. Never expand all saved gate rows into JSON.
    pub(crate) fn verify_generated_netmap(
        self,
        build: &crate::project::Build,
        current: &Value,
    ) -> crate::Result<()> {
        if self.direct() && same_region(&self.0, current, Region::Root) {
            return Ok(());
        }
        build.map_mismatch(&self.0, current, |key| {
            same_region(&self.0[key], &current[key], Region::Root.member(key))
        })
    }
}

#[derive(Clone, Copy)]
enum Region {
    Root,
    Definitions,
    Definition,
    Netlists,
    Target,
    Rows(&'static str),
    Other,
}

impl Region {
    fn member(self, name: &str) -> Self {
        match (self, name) {
            (Self::Root, "definitions") => Self::Definitions,
            (Self::Definitions, _) => Self::Definition,
            (Self::Definition, "netlists") => Self::Netlists,
            (Self::Netlists, "rtlil" | "gates") => Self::Target,
            (Self::Target, "cells") => Self::Rows("cells"),
            (Self::Target, "wires") => Self::Rows("wires"),
            _ => Self::Other,
        }
    }
}

// Compare the compact rows of the strict decoder with ordinary generated
// objects. Outside the exact netlist path, use normal JSON equality.
fn same_region(saved: &Value, current: &Value, region: Region) -> bool {
    if matches!(region, Region::Other) {
        return saved == current;
    }
    let (Some(a), Some(b)) = (saved.as_object(), current.as_object()) else {
        return false;
    };
    a.len() == b.len()
        && b.iter().all(|(name, value)| {
            let Some(previous) = a.get(name) else {
                return false;
            };
            match region {
                Region::Rows(table) => matches_row(previous, value, table),
                _ => same_region(previous, value, region.member(name)),
            }
        })
}

fn row_keys(table: &str) -> Option<(&'static str, &'static str)> {
    match table {
        "cells" => Some(("type", "output")),
        "wires" => Some(("msb", "lsb")),
        _ => None,
    }
}

// Borrow all fields from the generated map. Duplicating even one temporary
// JSON object per gate would cost millions of small allocations on large maps.
fn matches_row(saved: &Value, current: &Value, table: &str) -> bool {
    let (Some(row), Some((first, second))) = (saved.as_array(), row_keys(table)) else {
        return false;
    };
    let source = &current["source"];
    current.as_object().is_some_and(|obj| obj.len() == 4)
        && source.as_object().is_some_and(|obj| obj.len() == 3)
        && row.len() == 6
        && [
            current.get("line"),
            current.get(first),
            current.get(second),
            source.get("line"),
            source.get("column"),
            source.get("end_column"),
        ]
        .into_iter()
        .eq(row.iter().map(Some))
}

// Only the keys are implicit. Keep the original six JSON field values,
// including number representation, so equality has exactly the same rules.
// Both objects must contain exactly their expected keys. Any other shape
// can never equal a generated row and is represented by a null sentinel.
pub(crate) fn pack(mut row: Value, table: &str) -> Option<Value> {
    let fields = row.as_object_mut()?;
    if fields.len() != 4 {
        return None;
    }
    let mut source = fields.remove("source")?;
    let at = source.as_object_mut()?;
    if at.len() != 3 {
        return None;
    }
    let (first, second) = row_keys(table)?;
    Some(Value::Array(vec![
        fields.remove("line")?,
        fields.remove(first)?,
        fields.remove(second)?,
        at.remove("line")?,
        at.remove("column")?,
        at.remove("end_column")?,
    ]))
}

fn parse(text: &str) -> Result<Value> {
    parse_region(text, Region::Root)
}

/// Read JSON data without map-specific compaction. Reject duplicate keys,
/// including those spelled with different escapes in nested objects.
pub fn strict_json(text: &str) -> Result<Value> {
    parse_region(text, Region::Other)
}

fn parse_region(text: &str, region: Region) -> Result<Value> {
    // Validate the complete input first. A syntax error anywhere in the file
    // takes precedence over duplicate keys, depth and map freshness.
    let raw: &RawValue = serde_json::from_str(text)?;
    decode(&mut raw.get(), 0, region)
}

// Only descend through already validated delimiters. Scalar spelling, escapes
// and arbitrary-precision numbers are still decoded by serde_json. In
// particular an actual object key can never turn into a private number token.
fn decode(text: &mut &str, depth: usize, region: Region) -> Result<Value> {
    if depth >= 128 {
        return Err(Error::custom("recursion limit exceeded"));
    }
    let start = *text;
    if consume(text, '{') {
        let mut fields = Map::new();
        if !consume(text, '}') {
            loop {
                let key = scalar::<String>(text).map_err(|err| {
                    // A validated key cannot span lines. Rebase a malformed
                    // surrogate's byte offset on its containing object.
                    let offset = start.len() - text.len() + err.column();
                    let message = err.to_string();
                    positioned(
                        start,
                        offset,
                        message.rsplit_once(" at line ").map_or(&*message, |p| p.0),
                    )
                })?;
                let next = region.member(&key);
                let vacant = match fields.entry(key) {
                    Entry::Vacant(slot) => slot,
                    Entry::Occupied(old) => {
                        return Err(positioned(
                            start,
                            start.len() - text.trim_ascii_start().len(),
                            &format!("duplicate key {:?}", old.key()),
                        ));
                    }
                };
                expect(text, ':')?;
                let value = *text;
                match decode(text, depth + 1, next) {
                    Ok(field) => {
                        vacant.insert(match region {
                            Region::Rows(table) => pack(field, table).unwrap_or(Value::Null),
                            _ => field,
                        });
                    }
                    Err(err) if err.line() == 0 => {
                        // A depth error bubbles through arrays. The original
                        // object decoder skips trailing space and consumes a
                        // closing brace (but never a comma) before locating it.
                        let mut rest = value;
                        scalar::<&RawValue>(&mut rest)?;
                        rest = rest.trim_ascii_start();
                        rest = rest.strip_prefix('}').unwrap_or(rest);
                        return Err(positioned(
                            start,
                            start.len() - rest.len(),
                            &err.to_string(),
                        ));
                    }
                    Err(err) => return Err(err),
                }
                if !consume(text, ',') {
                    expect(text, '}')?;
                    break;
                }
            }
        }
        return Ok(Value::Object(fields));
    }
    if consume(text, '[') {
        let mut items = Vec::new();
        if !consume(text, ']') {
            loop {
                items.push(decode(text, depth + 1, Region::Other)?);
                if !consume(text, ',') {
                    expect(text, ']')?;
                    break;
                }
            }
        }
        return Ok(Value::Array(items));
    }
    scalar(text)
}

fn consume(text: &mut &str, token: char) -> bool {
    if let Some(rest) = text.trim_ascii_start().strip_prefix(token) {
        *text = rest.trim_ascii_start();
        true
    } else {
        false
    }
}

fn expect(text: &mut &str, token: char) -> Result<()> {
    if consume(text, token) {
        Ok(())
    } else {
        Err(Error::custom(format!("expected {token}")))
    }
}

fn scalar<'de, T: Deserialize<'de>>(text: &mut &'de str) -> Result<T> {
    let mut stream = serde_json::Deserializer::from_str(text).into_iter::<T>();
    let value = stream
        .next()
        .ok_or_else(|| Error::custom("missing value"))??;
    *text = &text[stream.byte_offset()..];
    Ok(value)
}

// serde_json reports one-based lines and byte columns relative to the
// innermost object. Only count those bytes on the error path.
fn positioned(start: &str, offset: usize, message: &str) -> Error {
    let prefix = &start.as_bytes()[..offset];
    let line = 1 + prefix.iter().filter(|&&b| b == b'\n').count();
    let column = prefix.rsplit(|&b| b == b'\n').next().unwrap().len();
    Error::custom(format!("{message} at line {line} column {column}"))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn ordinary_documents_never_pack_rows() {
        let text = r#"{"definitions":{"X":{"netlists":{"gates":{"cells":{"a":1}}}}}}"#;
        assert_eq!(
            strict_json(text).unwrap(),
            serde_json::from_str::<Value>(text).unwrap()
        );
        assert!(strict_json(r#"{"checks":{"a":1,"\u0061":2}}"#).is_err());
    }

    #[test]
    fn literal_keys_and_large_numbers_are_distinct() {
        let saved =
            parse(r#"{"$xumi$c0":[{"$serde_json::private::Number":"4"},18446744073709551619]}"#)
                .unwrap();
        assert!(saved["$xumi$c0"][0].is_object());
        assert_eq!(saved["$xumi$c0"][1].to_string(), "18446744073709551619");
    }

    #[test]
    fn first_error_and_position_are_local_to_the_failing_object() {
        let text = "{\n  \"a\": [{\"é\":1,\"\\u00e9\" \n  :2}]}";
        assert_eq!(
            parse(text).unwrap_err().to_string(),
            "duplicate key \"é\" at line 2 column 2"
        );
        assert!(parse(&format!("{text} !"))
            .unwrap_err()
            .to_string()
            .starts_with("trailing characters"));
        let deep = format!("{}{{\"k\":0\n}}{}", "[".repeat(127), "]".repeat(127));
        assert_eq!(
            parse(&deep).unwrap_err().to_string(),
            "recursion limit exceeded at line 2 column 1"
        );
    }
}
