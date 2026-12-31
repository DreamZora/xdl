//! Data-only primitive declarations. Pin values have a small expression grammar,
//! never arbitrary HDL fragments, even when a package was supplied explicitly.
use num_bigint::BigUint;
use serde_json::{Map, Value};
use std::collections::{BTreeMap, BTreeSet};
use std::path::PathBuf;
use xumi::project::valid_library_key;

const MAX_WIDTH: u64 = 65_536;
type Table = Map<String, Value>;

fn ident(name: &str) -> bool {
    !name.contains('.') && valid_library_key(name)
}

fn fields(value: &Value, required: &str, optional: &str) -> Result<(), String> {
    let table = value.as_object().ok_or("E_BIND: expected table")?;
    for key in required.split_whitespace() {
        if !table.contains_key(key) {
            return Err(format!("E_BIND: missing {key}"));
        }
    }
    for key in table.keys() {
        if !required
            .split_whitespace()
            .chain(optional.split_whitespace())
            .any(|k| k == key)
        {
            return Err(format!("E_BIND: unexpected field {key}"));
        }
    }
    Ok(())
}

fn named<'a>(spec: &'a Value, key: &str) -> Result<&'a Table, String> {
    spec[key]
        .as_object()
        .filter(|m| m.keys().all(|k| ident(k)))
        .ok_or_else(|| format!("E_BIND: invalid {key} table or names"))
}

fn literal(value: &Value) -> bool {
    if value.is_u64() {
        return true;
    }
    let Some(text) = value.as_str() else {
        return false;
    };
    if let Some(inner) = text.strip_prefix('"').and_then(|t| t.strip_suffix('"')) {
        return !inner.is_empty()
            && inner
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || b"_.-".contains(&b));
    }
    let Some((width, number)) = text.split_once('\'') else {
        return false;
    };
    if width.len() > 5 || width.starts_with('0') || !width.bytes().all(|b| b.is_ascii_digit()) {
        return false;
    }
    let Ok(width @ 1..=MAX_WIDTH) = width.parse::<u64>() else {
        return false;
    };
    let (radix, digits) = match number.as_bytes() {
        [b'b', digits @ ..] => (2, digits),
        [b'd', digits @ ..] => (10, digits),
        [b'h', digits @ ..] => (16, digits),
        _ => return false,
    };
    if digits.is_empty() || !digits.iter().all(u8::is_ascii_hexdigit) {
        return false;
    }
    // Bound the conversion by the declared width even for long strings of zeros.
    let Some(first) = digits.iter().position(|&b| b != b'0') else {
        return true;
    };
    let digits = &digits[first..];
    digits.len() <= width as usize
        && BigUint::parse_bytes(digits, radix).is_some_and(|n| n.bits() <= width)
}

fn lane_width<'a>(
    lane: &'a Value,
    output: &str,
    inputs: &Table,
    outputs: &Table,
    assigned: &mut BTreeSet<&'a str>,
) -> Result<u64, String> {
    let data = lane["data"]
        .as_str()
        .filter(|p| inputs.contains_key(*p) && assigned.insert(*p))
        .ok_or_else(|| format!("E_BIND: {output}: missing or reused data input"))?;
    if outputs.get(output) != Some(&inputs[data]) {
        return Err(format!("E_BIND: {output}: wrong output or data width"));
    }
    let width = inputs[data].as_u64().ok_or("E_BIND: missing data width")?;
    if !lane["reset_value"]
        .as_u64()
        .is_some_and(|v| u64::from(u64::BITS - v.leading_zeros()) <= width)
    {
        return Err(format!("E_BIND: {output}: invalid reset value"));
    }
    Ok(width)
}

fn behavior(spec: &Value, inputs: &Table, outputs: &Table) -> Result<(), String> {
    let b = &spec["behavior"];
    if b["kind"] == "combinational" {
        fields(b, "kind dependencies", "")?;
        let deps = named(b, "dependencies")?;
        if deps.len() != outputs.len() || !outputs.keys().all(|k| deps.contains_key(k)) {
            return Err("E_BIND: missing output dependencies".into());
        }
        for (port, terms) in deps {
            let mut seen = BTreeSet::new();
            if !terms.as_array().is_some_and(|terms| {
                terms.iter().all(|term| {
                    term.as_str()
                        .is_some_and(|k| inputs.contains_key(k) && seen.insert(k))
                })
            }) {
                return Err(format!("E_BIND: invalid dependencies for {port}"));
            }
        }
        return Ok(());
    }
    let required = match b["kind"].as_str() {
        Some("register") => "kind clock data output edge reset polarity reset_value priority",
        Some("pipeline") => "kind clock edge reset polarity priority lanes",
        _ => return Err("E_BIND: unsupported behavior kind".into()),
    };
    fields(b, required, "enable")?;
    let mut assigned = BTreeSet::new();
    for role in ["clock", "reset", "enable"] {
        if let Some(name) = b.get(role) {
            let port = name
                .as_str()
                .filter(|p| inputs.contains_key(*p) && assigned.insert(*p))
                .ok_or_else(|| format!("E_BIND: invalid register {role} input"))?;
            if inputs[port] != 1 {
                return Err(format!("E_BIND: {role} must be one bit"));
            }
        }
    }
    if !matches!(b["edge"].as_str(), Some("rising" | "falling"))
        || !matches!(b["polarity"].as_str(), Some("high" | "low"))
        || b["priority"] != "reset"
    {
        return Err("E_BIND: invalid edge, reset polarity or priority".into());
    }
    if b["kind"] == "pipeline" {
        let lanes = named(b, "lanes")?;
        if lanes.len() != outputs.len() {
            return Err("E_BIND: expected one lane per output".into());
        }
        let latency = spec["latency"]
            .as_u64()
            .filter(|n| (1..=MAX_WIDTH).contains(n))
            .ok_or("E_BIND: invalid pipeline latency")?;
        let mut bits = 0;
        for (output, lane) in lanes {
            fields(lane, "data reset_value", "")?;
            // Each factor and the previous running total are bounded by MAX_WIDTH.
            bits += latency * lane_width(lane, output, inputs, outputs, &mut assigned)?;
            if bits > MAX_WIDTH {
                return Err("E_BIND: pipeline state exceeds 65536 bits".into());
            }
        }
        if spec["state_bits"] != bits {
            return Err(format!("E_BIND: expected {bits} pipeline state bits"));
        }
    } else {
        let output = b["output"]
            .as_str()
            .ok_or("E_BIND: missing register output")?;
        if outputs.len() != 1 {
            return Err("E_BIND: expected one register output".into());
        }
        lane_width(b, output, inputs, outputs, &mut assigned)?;
    }
    if assigned.len() != inputs.len() {
        return Err("E_BIND: unassigned input".into());
    }
    Ok(())
}

pub(super) fn validate(spec: &Value, files: &BTreeMap<String, PathBuf>) -> Result<(), String> {
    fields(spec, "logical device cell parameters inputs outputs latency state_bits behavior input_pins output_pins",
           "model model_sha256 cell_parameters")?;
    if !spec["logical"]
        .as_str()
        .is_some_and(|s| s.contains('.') && valid_library_key(s))
    {
        return Err("E_BIND: expected a logical library key and member".into());
    }
    if !spec["device"].as_str().is_some_and(|s| {
        !s.is_empty()
            && !s.starts_with(['.', '-'])
            && s.bytes()
                .all(|b| b.is_ascii_alphanumeric() || b"_.-".contains(&b))
    }) {
        return Err("E_BIND: invalid device".into());
    }
    if !spec["cell"].as_str().is_some_and(ident) {
        return Err("E_BIND: invalid physical cell identifier".into());
    }
    match (spec.get("model"), spec.get("model_sha256")) {
        (Some(model), None) => {
            if !model.as_str().is_some_and(|k| files.contains_key(k)) {
                return Err("E_MODEL: undeclared model file".into());
            }
        }
        (None, Some(hash)) => {
            if !hash.as_str().is_some_and(|s| {
                s.len() == 64
                    && s.bytes()
                        .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
            }) {
                return Err("E_MODEL: invalid model digest".into());
            }
        }
        _ => return Err("E_MODEL: choose model or model_sha256".into()),
    }
    if !named(spec, "parameters")?.values().all(Value::is_u64) {
        return Err("E_BIND: invalid Xumi parameter".into());
    }
    if spec.get("cell_parameters").is_some()
        && !named(spec, "cell_parameters")?.values().all(literal)
    {
        return Err("E_BIND: invalid cell parameter literal".into());
    }
    if !spec["latency"].is_u64() || !spec["state_bits"].is_u64() {
        return Err("E_BIND: invalid latency or state".into());
    }
    let inputs = named(spec, "inputs")?;
    let outputs = named(spec, "outputs")?;
    if outputs.is_empty() || outputs.keys().any(|key| inputs.contains_key(key)) {
        return Err("E_BIND: duplicate ports or no output".into());
    }
    if !inputs
        .values()
        .chain(outputs.values())
        .all(|w| matches!(w.as_u64(), Some(1..=MAX_WIDTH)))
    {
        return Err("E_BIND: invalid port width".into());
    }
    behavior(spec, inputs, outputs)?;
    connections(spec, None).map(|_| ())
}

// A full bus reference is O(1). Track only explicitly indexed bits, so
// validating many wide ports never allocates their declared widths.
struct Port<'a> {
    width: usize,
    target: &'a str,
    whole: bool,
    bits: BTreeSet<usize>,
}

struct Ports<'a> {
    input: bool,
    ports: BTreeMap<&'a str, Port<'a>>,
}

impl Ports<'_> {
    fn atom(&mut self, text: &str, bit: bool) -> Result<(String, usize), String> {
        if self.input && matches!(text, "0" | "1") {
            return Ok((format!("1'b{text}"), 1));
        }
        let invalid = || format!("invalid reference {text:?}");
        let (prefix, body) = match text.strip_prefix('!') {
            Some(name) if self.input => ("~", name),
            Some(_) => return Err(invalid()),
            None => ("", text),
        };
        let (name, index) = match body.split_once('[') {
            Some((name, tail)) => {
                let digits = tail.strip_suffix(']').ok_or_else(invalid)?;
                if digits.len() > 5 || !digits.bytes().all(|b| b.is_ascii_digit()) {
                    return Err(invalid());
                }
                (name, Some(digits.parse::<usize>().map_err(|_| invalid())?))
            }
            None => (body, None),
        };
        let port = self.ports.get_mut(name).ok_or_else(invalid)?;
        let mut expr = format!("{prefix}{}", port.target);
        if let Some(i) = index {
            if i >= port.width {
                return Err(format!("{name}[{i}] exceeds width {}", port.width));
            }
            if (port.whole || !port.bits.insert(i)) && !self.input {
                return Err(format!("duplicate output {name}[{i}]"));
            }
            if port.width > 1 {
                expr.push_str(&format!("[{i}]"));
            }
            Ok((expr, 1))
        } else {
            if bit && port.width != 1 {
                return Err(format!("missing bit index on {name}"));
            }
            if !self.input && (port.whole || !port.bits.is_empty()) {
                return Err(format!("duplicate output {name}"));
            }
            port.whole = true;
            Ok((expr, port.width))
        }
    }

    fn expression(&mut self, value: &Value, bit: bool) -> Result<String, String> {
        let text = value.as_str().ok_or("expected a port reference")?;
        let mut parts = text.split('|').map(str::trim);
        let (mut expr, width) = self.atom(parts.next().unwrap_or_default(), bit)?;
        for part in parts {
            if !self.input {
                return Err("expression on output".into());
            }
            let (term, other_width) = self.atom(part, bit)?;
            if width != other_width {
                return Err("mixed pin widths".into());
            }
            expr.push_str(" | ");
            expr.push_str(&term);
        }
        Ok(expr)
    }

    fn connection(&mut self, value: &Value) -> Result<String, String> {
        let Some(bits) = value.as_array() else {
            return self.expression(value, false);
        };
        if bits.is_empty() || bits.len() > MAX_WIDTH as usize {
            return Err("invalid bit list width".into());
        }
        // Packages list the least significant bit first. Verilog and
        // SystemVerilog both concatenate from most to least significant.
        let mut text = String::from("{");
        for (i, bit) in bits.iter().rev().enumerate() {
            if i != 0 {
                text.push_str(", ");
            }
            text.push_str(&self.expression(bit, true)?);
        }
        text.push('}');
        Ok(text)
    }
}

fn connections(spec: &Value, names: Option<&Value>) -> Result<Value, String> {
    let mut result = Table::new();
    for direction in ["input", "output"] {
        let mut ports = Ports {
            input: direction == "input",
            ports: BTreeMap::new(),
        };
        for (name, value) in named(spec, &format!("{direction}s"))? {
            let width = value
                .as_u64()
                .filter(|n| (1..=MAX_WIDTH).contains(n))
                .ok_or_else(|| format!("E_PIN: invalid width for {name}"))?
                as usize;
            // Use the emitter's spelling verbatim, including the mandatory
            // trailing space after an escaped RTL keyword.
            let target = match names {
                None => name,
                Some(map) => map[name]
                    .as_str()
                    .ok_or_else(|| format!("E_PIN: no RTL name for {name}"))?,
            };
            ports.ports.insert(
                name,
                Port {
                    width,
                    target,
                    whole: false,
                    bits: BTreeSet::new(),
                },
            );
        }
        for (pin, value) in named(spec, &format!("{direction}_pins"))? {
            if result.contains_key(pin) {
                return Err(format!("E_PIN: duplicate physical pin {pin}"));
            }
            let expr = ports
                .connection(value)
                .map_err(|e| format!("E_PIN: {pin}: {e}"))?;
            result.insert(pin.clone(), Value::String(expr));
        }
        for (name, port) in ports.ports {
            if !port.whole && port.bits.len() != port.width {
                let first = port
                    .bits
                    .iter()
                    .enumerate()
                    .find_map(|(i, &n)| (i != n).then_some(i))
                    .unwrap_or(port.bits.len());
                return Err(format!("E_PIN: {name}[{first}] has no connections"));
            }
        }
    }
    Ok(Value::Object(result))
}

pub(super) fn pin_connections(spec: &Value, names: &Value) -> Result<Value, String> {
    connections(spec, Some(names))
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn sample() -> Value {
        json!({
            "logical":"lab.bits.Join", "device":"example-1.1", "cell":"Comb",
            "model_sha256":"0123abcd".repeat(8), "parameters":{"W":2},
            "inputs":{"a":2,"s":1}, "outputs":{"q":2}, "state_bits":0, "latency":0,
            "behavior":{"kind":"combinational","dependencies":{"q":["a","s"]}},
            "input_pins":{"I":["a[1] | !s","a[0]"], "S":"s[0]", "C":"1"},
            "output_pins":{"O":["q[0]","q[1]"]},
            "cell_parameters":{"INIT":"4'b0110","MODE":"\"fast.1\"","N":2}
        })
    }

    fn rejects(mut spec: Value, path: &str, value: Value, code: &str) {
        *spec.pointer_mut(path).unwrap() = value;
        let err = validate(&spec, &BTreeMap::new()).unwrap_err();
        assert!(err.starts_with(code), "{path}: {err}");
    }

    #[test]
    fn literal_width_and_syntax() {
        for good in [
            "1'b0",
            "1'd1",
            "3'h7",
            "8'd255",
            "64'hFF00F0F0CCCCAAAA",
            "64'd18446744073709551615",
            "65'h10000000000000000",
            "65536'd0",
            "\"foo_1.0-b\"",
        ] {
            assert!(literal(&json!(good)), "{good}");
        }
        for bad in [
            "0'b0",
            "1'b2",
            "2'b10_",
            "8'd256",
            "8'dFF",
            "4'h",
            "64'd18446744073709551616",
            "65537'h1",
            "4'h1); assign y=1",
            "4'hx",
            "2'h+1",
            "01'b0",
            "1'd١",
            "\"x\"); //",
        ] {
            assert!(!literal(&json!(bad)), "{bad}");
        }
        for bad in [
            json!(true),
            json!(-1),
            json!(3.1),
            json!("1'b1\n"),
            json!(format!("2'h{}", "F".repeat(100000))),
        ] {
            assert!(!literal(&bad));
        }
    }

    #[test]
    fn complete_coverage_preserves_escaped_identifiers() {
        let spec = sample();
        validate(&spec, &BTreeMap::new()).unwrap();
        let names = json!({"a":"\\wire ", "s":"flag", "q":"Q"});
        assert_eq!(
            pin_connections(&spec, &names).unwrap(),
            json!({
                "I":"{\\wire [0], \\wire [1] | ~flag}", "S":"flag", "C":"1'b1",
                "O":"{Q[1], Q[0]}"
            })
        );
        assert!(pin_connections(&spec, &json!({"a":"a","q":"Q"})).is_err());
    }

    #[test]
    fn pins_reject_omissions_extra_drivers_and_hdl() {
        for (path, value) in [
            ("/input_pins/I", json!("a[1]")),
            ("/input_pins/I", json!("a | s")),
            ("/input_pins/I", json!(["a", "s"])),
            ("/input_pins/I", json!("a[2]")),
            ("/input_pins/I", json!("a[000000]")),
            ("/input_pins/I", json!("a; endmodule")),
            ("/input_pins/I", json!("a | +1")),
            ("/output_pins/O", json!(["q[1]", "q[1]"])),
            ("/output_pins", json!({"O":"q", "X":"q[0]"})),
            ("/output_pins", json!({"S":"q"})),
            ("/output_pins/O", json!([])),
            ("/output_pins/O", json!("q|q")),
            ("/output_pins/O", json!("!q")),
        ] {
            rejects(sample(), path, value, "E_PIN");
        }
    }

    #[test]
    fn schema_and_model_are_checked_before_use() {
        for (path, value) in [
            ("/logical", json!("Join")),
            ("/device", json!("-x")),
            ("/cell", json!("X\nendmodule")),
            ("/parameters/W", json!(true)),
            ("/cell_parameters/INIT", json!("~x")),
            ("/cell_parameters", json!({"I()":1})),
            ("/inputs/a", json!(65537)),
            ("/inputs/s", json!(0)),
            ("/latency", json!(-1)),
            ("/behavior/dependencies/q", json!(["s", "s"])),
            ("/behavior/dependencies/q", json!(["q"])),
            ("/behavior/dependencies", json!({"other":[]})),
        ] {
            rejects(sample(), path, value, "E_BIND");
        }
        rejects(sample(), "/model_sha256", json!("A".repeat(64)), "E_MODEL");
        let mut spec = sample();
        spec["model"] = json!("logic");
        let files = BTreeMap::from([("logic".into(), PathBuf::from("Comb.v"))]);
        assert!(validate(&spec, &files).unwrap_err().starts_with("E_MODEL"));
        spec.as_object_mut().unwrap().remove("model_sha256");
        assert!(validate(&spec, &BTreeMap::new())
            .unwrap_err()
            .starts_with("E_MODEL"));
        validate(&spec, &files).unwrap();
        spec["extra"] = json!(1);
        assert!(validate(&spec, &files)
            .unwrap_err()
            .contains("unexpected field extra"));
    }

    #[test]
    fn pipeline_requires_distinct_roles_reset_values_and_bounded_state() {
        let mut spec = json!({
            "logical":"lab.bits.Delay", "device":"lab", "cell":"Bundle",
            "model_sha256":"0123abcd".repeat(8), "parameters":{},
            "inputs":{"clk":1,"rst":1,"ce":1,"d":3,"tag":1}, "outputs":{"q":3,"flag":1},
            "state_bits":12, "latency":3,
            "behavior":{"kind":"pipeline","clock":"clk","reset":"rst","edge":"rising",
                "enable":"ce","polarity":"high","priority":"reset",
                "lanes":{"q":{"data":"d","reset_value":7},"flag":{"data":"tag","reset_value":1}}},
            "input_pins":{"CK":"clk","R":"rst","E":"ce","D":"d","A":"tag"},
            "output_pins":{"Q":"q","B":"flag"}
        });
        validate(&spec, &BTreeMap::new()).unwrap();
        for (path, value) in [
            ("/behavior/priority", json!("enable")),
            ("/behavior/enable", json!("tag")),
            ("/behavior/enable", json!("rst")),
            ("/behavior/lanes", json!({})),
            ("/behavior/lanes/q", json!({"data":"d"})),
            (
                "/behavior/lanes/q",
                json!({"data":"d","reset_value":0,"extra":1}),
            ),
            ("/behavior/lanes/q/reset_value", json!(8)),
            ("/behavior/lanes/q/reset_value", json!(true)),
            ("/behavior/lanes/flag/data", json!("d")),
            ("/behavior/lanes/flag/data", json!("rst")),
            ("/inputs/ce", json!(2)),
            ("/inputs/tag", json!(2)),
            ("/state_bits", json!(11)),
            ("/latency", json!(0)),
            ("/latency", json!(65537)),
        ] {
            rejects(spec.clone(), path, value, "E_BIND");
        }
        spec["behavior"].as_object_mut().unwrap().remove("enable");
        assert!(validate(&spec, &BTreeMap::new())
            .unwrap_err()
            .contains("unassigned"));
        spec["inputs"].as_object_mut().unwrap().remove("ce");
        spec["input_pins"].as_object_mut().unwrap().remove("E");
        spec["latency"] = json!(16384);
        spec["state_bits"] = json!(65536);
        validate(&spec, &BTreeMap::new()).unwrap();
        spec["latency"] = json!(16385);
        rejects(spec, "/state_bits", json!(65540), "E_BIND");
    }

    #[test]
    fn register_roles_and_reset_fit() {
        let mut spec = sample();
        spec["inputs"] = json!({"a":2,"s":1,"rst":1});
        spec["input_pins"]["R"] = json!("!rst");
        spec["latency"] = json!(1);
        spec["state_bits"] = json!(2);
        spec["behavior"] = json!({"kind":"register","clock":"s","edge":"falling","reset":"rst","polarity":"low","data":"a","output":"q","reset_value":3,"priority":"reset"});
        validate(&spec, &BTreeMap::new()).unwrap();
        spec["inputs"]["en"] = json!(1);
        spec["input_pins"]["E"] = json!("en | !rst");
        spec["behavior"]["enable"] = json!("en");
        validate(&spec, &BTreeMap::new()).unwrap();
        for (path, value) in [
            ("/inputs/s", json!(2)),
            ("/outputs/q", json!(1)),
            ("/behavior/clock", json!("rst")),
            ("/behavior/edge", json!("both")),
            ("/behavior/priority", json!("enable")),
            ("/behavior/reset_value", json!(4)),
            ("/behavior/reset_value", json!(-1)),
        ] {
            rejects(spec.clone(), path, value, "E_BIND");
        }
    }
}
