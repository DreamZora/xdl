use serde::de::{self, MapAccess, Visitor};
use serde::{Deserialize, Deserializer, Serialize};
use std::collections::{BTreeMap, BTreeSet};
use std::fmt;
use std::marker::PhantomData;

// JSON member order is part of the tie break when two outputs first differ
// at the same event. Reject ambiguous duplicates instead of keeping the last.
fn ordered<'de, V: Deserialize<'de>, D: Deserializer<'de>>(
    deserializer: D,
) -> Result<Vec<(String, V)>, D::Error> {
    struct Fields<V>(PhantomData<V>);
    impl<'de, V: Deserialize<'de>> Visitor<'de> for Fields<V> {
        type Value = Vec<(String, V)>;

        fn expecting(&self, f: &mut fmt::Formatter) -> fmt::Result {
            f.write_str("an object with unique keys")
        }

        fn visit_map<M: MapAccess<'de>>(self, mut map: M) -> Result<Self::Value, M::Error> {
            let mut fields = Vec::new();
            let mut seen = BTreeSet::new();
            while let Some(key) = map.next_key::<String>()? {
                if !seen.insert(key.clone()) {
                    return Err(de::Error::custom(format!("duplicate key {key}")));
                }
                fields.push((key, map.next_value()?));
            }
            Ok(fields)
        }
    }
    deserializer.deserialize_map(Fields(PhantomData))
}

pub(super) fn indexed<'de, V: Deserialize<'de>, D: Deserializer<'de>>(
    deserializer: D,
) -> Result<BTreeMap<String, V>, D::Error> {
    ordered(deserializer).map(|pairs| pairs.into_iter().collect())
}

pub(super) fn object<'de, T: Deserialize<'de>>(raw: &'de [u8]) -> Result<T, String> {
    if !raw.trim_ascii_start().starts_with(b"{") {
        return Err("expected a JSON object".into());
    }
    serde_json::from_slice(raw).map_err(|e| e.to_string())
}

fn identifier(text: &str) -> bool {
    !text.is_empty()
        && !text.as_bytes()[0].is_ascii_digit()
        && text.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'_')
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Model {
    pub sources: Vec<String>,
    #[serde(deserialize_with = "indexed")]
    pub files: BTreeMap<String, String>,
    pub defines: Vec<String>,
}

fn model<'de, D: Deserializer<'de>>(deserializer: D) -> Result<Option<Model>, D::Error> {
    let raw = <&serde_json::value::RawValue>::deserialize(deserializer)?;
    let model: Model = object(raw.get().as_bytes()).map_err(de::Error::custom)?;
    let mut names = BTreeSet::new();
    if model.sources.is_empty()
        || model
            .sources
            .iter()
            .any(|s| !model.files.contains_key(s) || !names.insert(s))
    {
        return Err(de::Error::custom("unbound or duplicate model source"));
    }
    for (key, hash) in &model.files {
        let token = |b: u8| b.is_ascii_alphanumeric() || b == b'_';
        if !key.bytes().next().is_some_and(token)
            || !key.bytes().all(|b| token(b) || matches!(b, b'.' | b'-'))
            || hash.len() != 64
            || !hash
                .bytes()
                .all(|b| b.is_ascii_hexdigit() && !b.is_ascii_uppercase())
        {
            return Err(de::Error::custom(format!(
                "invalid model file or digest {key}"
            )));
        }
    }
    names.clear();
    if model
        .defines
        .iter()
        .any(|s| !identifier(s) || !names.insert(s))
    {
        return Err(de::Error::custom("invalid preprocessor switch"));
    }
    Ok(Some(model))
}

pub(super) type Ports = Vec<(String, usize)>;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Plan {
    format: String,
    pub top: String,
    #[serde(deserialize_with = "ordered")]
    pub inputs: Ports,
    #[serde(deserialize_with = "ordered")]
    pub outputs: Ports,
    #[serde(deserialize_with = "indexed")]
    pub cells: BTreeMap<String, usize>,
    pub links: Vec<[String; 2]>,
    #[serde(deserialize_with = "indexed")]
    pub clocks: BTreeMap<String, String>,
    pub events: usize,
    pub warmup: usize,
    #[serde(default, deserialize_with = "model")]
    pub model: Option<Model>,
}

impl Plan {
    pub(super) fn parse(raw: &[u8]) -> Result<Self, String> {
        let plan: Self = object(raw)?;
        if plan.format != "xumi-replay-v1" || !identifier(&plan.top) {
            return Err("invalid replay format or top".into());
        }
        if plan.cells.is_empty() || plan.cells.iter().any(|(k, v)| k.is_empty() || *v == 0) {
            return Err("expected nonempty cell inventory".into());
        }
        let mut seen = BTreeSet::new();
        for ports in [&plan.inputs, &plan.outputs] {
            if ports.is_empty()
                || ports
                    .iter()
                    .any(|(k, w)| !identifier(k) || !seen.insert(k) || !(1..=65536).contains(w))
            {
                return Err("invalid or duplicate port".into());
            }
        }
        for (clock, edge) in &plan.clocks {
            if !matches!(edge.as_str(), "rising" | "falling")
                || !plan.inputs.iter().any(|(k, w)| k == clock && *w == 1)
            {
                return Err(format!("invalid clock declaration: {clock}"));
            }
        }
        if plan.warmup >= plan.events || plan.events > i32::MAX as usize {
            return Err("invalid event coverage".into());
        }
        Ok(plan)
    }
}

pub(super) fn check_receipt(raw: &[u8], expected: &BTreeMap<&str, String>) -> Result<(), String> {
    #[derive(Deserialize)]
    #[serde(deny_unknown_fields)]
    struct Receipt {
        contract: String,
        netlist: String,
        vectors: String,
    }
    let receipt: Receipt = object(raw)?;
    if receipt.contract != expected["contract"]
        || receipt.netlist != expected["netlist"]
        || receipt.vectors != expected["vectors"]
    {
        return Err("receipt does not match artifacts".into());
    }
    Ok(())
}
