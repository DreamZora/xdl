//! Decode saved maps without letting a later member overwrite an earlier one.
use serde::de::{Deserialize, Error as _};
use serde_json::{map::Entry, value::RawValue, Error, Map, Result, Value};

pub fn parse(text: &str) -> Result<Value> {
    // Validate the complete input first. A syntax error anywhere in the file
    // takes precedence over duplicate keys, depth and map freshness.
    let raw: &RawValue = serde_json::from_str(text)?;
    decode(&mut raw.get(), 0)
}

// Only descend through already validated delimiters. Scalar spelling, escapes
// and arbitrary-precision numbers are still decoded by serde_json. In
// particular an actual object key can never turn into a private number token.
fn decode(text: &mut &str, depth: usize) -> Result<Value> {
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
                match decode(text, depth + 1) {
                    Ok(field) => {
                        vacant.insert(field);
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
                items.push(decode(text, depth + 1)?);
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
    fn literal_keys_and_large_numbers_are_distinct() {
        let saved =
            parse(r#"{"$xdl$c0":[{"$serde_json::private::Number":"4"},18446744073709551619]}"#)
                .unwrap();
        assert!(saved["$xdl$c0"][0].is_object());
        assert_eq!(saved["$xdl$c0"][1].to_string(), "18446744073709551619");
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
