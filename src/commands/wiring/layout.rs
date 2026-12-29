//! Explicit, contiguous low-to-high field tables shared with records.
use num_bigint::BigUint;
use serde_json::Value;
use std::collections::BTreeSet;
use std::fmt::Write as _;

pub(crate) struct Field {
    pub name: String,
    pub low: usize,
    pub width: usize,
    pub word_width: usize,
    pub origin: String,
}

impl Field {
    pub(super) fn high(&self) -> usize {
        self.low + self.width - 1
    }

    pub(super) fn mask(&self) -> BigUint {
        ((BigUint::from(1u8) << self.width) - 1u8) << self.low
    }
}

pub(crate) fn identifier(name: &str) -> bool {
    matches!(
        name.as_bytes().first(),
        Some(b'a'..=b'z' | b'A'..=b'Z' | b'_')
    ) && name.bytes().all(|c| c.is_ascii_alphanumeric() || c == b'_')
}

pub(crate) fn layout(spec: &Value, origin: &str) -> Result<Vec<Field>, String> {
    if !spec.as_object().is_some_and(|obj| {
        obj.len() == 2 && obj.contains_key("width") && obj.contains_key("fields")
    }) {
        return Err(format!("{origin}: expected width and fields"));
    }
    let word_width = spec["width"]
        .as_u64()
        .filter(|n| (1..=4096).contains(n))
        .ok_or_else(|| format!("{origin}: expected width 1..4096"))? as usize;
    let rows = spec["fields"]
        .as_array()
        .filter(|v| !v.is_empty())
        .ok_or_else(|| format!("{origin}: expected nonempty fields"))?;
    let mut fields = Vec::new();
    let mut names = BTreeSet::new();
    let mut low = 0;
    for (i, row) in rows.iter().enumerate() {
        let at = format!("{origin}/fields/{i}");
        let [name, start, size] = row.as_array().map(Vec::as_slice).unwrap_or_default() else {
            return Err(format!("{at}: expected [name, low, width]"));
        };
        let name = name
            .as_str()
            .filter(|n| identifier(n))
            .ok_or_else(|| format!("{at}: invalid field name {name}"))?;
        if !names.insert(name) {
            return Err(format!("{at}: duplicate field {name}"));
        }
        let Some((start, size)) = start.as_u64().zip(size.as_u64().filter(|&n| n > 0)) else {
            return Err(format!("{at}: invalid low or width for {name}"));
        };
        if start != low as u64 {
            return Err(format!(
                "{at}: {name} overlap, gap or wrong order, expected low {low}, got {start}"
            ));
        }
        if size > (word_width - low) as u64 {
            return Err(format!(
                "{at}: {name} extends beyond bit {}",
                word_width - 1
            ));
        }
        let width = size as usize;
        fields.push(Field {
            name: name.into(),
            low,
            width,
            word_width,
            origin: at,
        });
        low += width;
    }
    if low != word_width {
        return Err(format!("{origin}: missing bits {}..{low}", word_width - 1));
    }
    Ok(fields)
}

fn packed(fields: &[Field]) -> String {
    if let [field] = fields {
        return format!("value_{}", field.name);
    }
    let (low, high) = fields.split_at(fields.len() / 2);
    format!("cat({}, {})", packed(high), packed(low))
}

fn kind(width: usize) -> String {
    if width == 1 {
        "bit".into()
    } else {
        format!("uint[{width}]")
    }
}

pub(crate) fn generate(
    name: &str,
    fields: &[Field],
    types: Option<&[String]>,
) -> Result<String, String> {
    if fields.is_empty() || types.is_some_and(|types| types.len() != fields.len()) {
        return Err(format!("{name}: expected one type per field"));
    }
    let width = fields[0].word_width;
    let word = if width == 1 && types.is_some_and(|types| types[0] != "bit") {
        "uint[1]".into()
    } else {
        kind(width)
    };
    let mut ports = vec![
        format!("in raw_word: {word}"),
        format!("out packed_word: {word}"),
    ];
    let mut pack = packed(fields);
    if fields.len() == 1 && types.is_some_and(|types| types[0] == format!("sint[{width}]")) {
        pack = format!("as_uint({pack})");
    }
    let mut body = format!("    drive packed_word = {pack}\n");
    for (i, field) in fields.iter().enumerate() {
        let Field {
            name: pin,
            low,
            width: size,
            origin,
            ..
        } = field;
        let high = field.high();
        let default = kind(*size);
        let typ = types.map_or(&default, |v| &v[i]);
        let signed = *typ == format!("sint[{size}]");
        if !signed && typ != &default && *typ != format!("uint[{size}]") {
            return Err(format!("{origin}: field type and width differ"));
        }
        ports.extend([
            format!("in value_{pin}: {typ}"),
            format!("out read_{pin}: {typ}"),
            format!("out mask_{pin}: {word}"),
        ]);
        let mut extract = if typ == "bit" {
            format!("bit_at(raw_word, {low})")
        } else {
            format!("slice(raw_word, {high}, {low})")
        };
        if signed {
            extract = format!("as_sint({extract})");
        }
        writeln!(body, "    // {} [{high}:{low}]", super::quote(origin)).unwrap();
        writeln!(body, "    drive read_{pin} = {extract}").unwrap();
        writeln!(body, "    drive mask_{pin} = {}", field.mask()).unwrap();
    }
    Ok(format!(
        "module Layout_{name}(\n    {}\n) {{\n{body}}}\n",
        ports.join(",\n    ")
    ))
}
