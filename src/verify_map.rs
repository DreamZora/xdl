//! Decode saved maps without letting a later member overwrite an earlier one.
use serde::de::{Deserializer, Error, MapAccess, Visitor};
use serde_json::{value::RawValue, Map, Value};
use std::fmt;

pub fn parse(text: &str) -> serde_json::Result<Value> {
    decode(serde_json::from_str(text)?, 0)
}

// RawValue keeps the exact scalar spelling for serde_json (including wide
// integers) and distinguishes genuine object keys from serde's private tokens.
fn decode(raw: &RawValue, depth: usize) -> serde_json::Result<Value> {
    // Each nested RawValue has a fresh decoder. Keep the usual depth guard.
    if depth >= 128 {
        return Err(serde_json::Error::custom("recursion limit exceeded"));
    }
    let text = raw.get();
    match text.as_bytes()[0] {
        b'{' => serde_json::Deserializer::from_str(text).deserialize_map(Object(depth + 1)),
        b'[' => serde_json::from_str::<Vec<&RawValue>>(text)?
            .into_iter()
            .map(|item| decode(item, depth + 1))
            .collect::<Result<_, _>>()
            .map(Value::Array),
        _ => serde_json::from_str(text),
    }
}

struct Object(usize);

impl<'de> Visitor<'de> for Object {
    type Value = Value;

    fn expecting(&self, f: &mut fmt::Formatter) -> fmt::Result {
        f.write_str("a JSON object with unique keys")
    }

    fn visit_map<A: MapAccess<'de>>(self, mut fields: A) -> Result<Value, A::Error> {
        let mut object = Map::new();
        while let Some(key) = fields.next_key::<String>()? {
            if object.contains_key(&key) {
                return Err(A::Error::custom(format!("duplicate key {key:?}")));
            }
            let raw = fields.next_value::<&RawValue>()?;
            object.insert(key, decode(raw, self.0).map_err(A::Error::custom)?);
        }
        Ok(Value::Object(object))
    }
}
