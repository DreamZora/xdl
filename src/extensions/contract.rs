//! Check an explicit physical binding against an elaborated leaf and its RTL map.
//! This never runs a model, and cannot infer its behavior from pin names.
use serde_json::{json, Map, Value};
use std::collections::{BTreeMap, BTreeSet};

fn text<'a>(row: &'a Value, key: &str) -> Result<&'a str, String> {
    row[key]
        .as_str()
        .ok_or_else(|| format!("E_CONTRACT: missing {key}"))
}

fn table<'a>(row: &'a Value, key: &str) -> Result<&'a Map<String, Value>, String> {
    row[key]
        .as_object()
        .ok_or_else(|| format!("E_CONTRACT: missing {key} table"))
}

fn node<'a>(block: &'a Value, id: &Value) -> Result<&'a Value, String> {
    id.as_u64()
        .and_then(|i| usize::try_from(i).ok())
        .and_then(|i| block["nodes"].get(i))
        .ok_or_else(|| format!("E_CONTRACT: invalid IR node {id}"))
}

// Follow wires as well as expression arguments. Shared subexpressions and
// repeated references each contribute once to the output's dependency set.
fn dependencies<'a>(block: &'a Value, drive: &'a Value) -> Result<BTreeSet<&'a str>, String> {
    let mut inputs = BTreeSet::new();
    let mut seen = BTreeSet::new();
    let mut todo = vec![drive];
    while let Some(index) = todo.pop() {
        if !seen.insert(index.as_u64()) {
            continue;
        }
        let term = node(block, index)?;
        if term["op"] == "ref" {
            let name = text(term, "signal")?;
            let signal = &block["signals"][name];
            if signal["role"] == "wire" {
                todo.push(&signal["bind"]);
            } else {
                inputs.insert(name);
            }
        }
        todo.extend(
            term["args"]
                .as_array()
                .ok_or("E_CONTRACT: missing IR arguments")?,
        );
    }
    Ok(inputs)
}

fn reference<'a>(block: &'a Value, id: &Value) -> Result<&'a str, String> {
    let term = node(block, id)?;
    if term["op"] != "ref" {
        return Err("E_CONTRACT: expected a direct signal reference".into());
    }
    text(term, "signal")
}

fn predecessor<'a>(
    block: &'a Value,
    name: &str,
    next: &Value,
    enable: Option<&Value>,
) -> Result<&'a str, String> {
    let Some(enable) = enable else {
        return reference(block, next);
    };
    let update = node(block, next)?;
    let args = &update["args"];
    if update["op"] != "mux"
        || !args.as_array().is_some_and(|a| a.len() == 3)
        || enable != reference(block, &args[0])?
        || reference(block, &args[2])? != name
    {
        return Err(format!(
            "E_CONTRACT: {name}: expected active-high enable, new data and old-state hold"
        ));
    }
    reference(block, &args[1])
}

fn sequential(block: &Value, binding: &Value, mut unused: BTreeSet<&str>) -> Result<(), String> {
    let b = &binding["behavior"];
    let latency = binding["latency"]
        .as_u64()
        .filter(|&n| n > 0)
        .ok_or("E_CONTRACT: invalid latency")?;
    if b["kind"] == "register" && latency != 1 {
        return Err("E_CONTRACT: expected register latency 1".into());
    }
    let domains = table(block, "domains")?;
    let (key, domain) = domains
        .iter()
        .next()
        .filter(|_| domains.len() == 1)
        .ok_or("E_CONTRACT: expected a single register domain")?;
    if domain["clock"] != b["clock"] || domain["edge"] != b["edge"] {
        return Err(format!(
            "E_CONTRACT: clock or edge mismatch, IR uses {} {}",
            domain["clock"], domain["edge"]
        ));
    }
    let reset = json!({"mode":"sync", "signal":b["reset"], "active_high":b["polarity"] == "high",
                       "priority":"before_update", "release_stages":0});
    if domain["reset"] != reset {
        return Err(
            "E_CONTRACT: expected synchronous reset with declared polarity and reset priority"
                .into(),
        );
    }

    // Work backwards from each output. Consuming each register exactly once
    // rejects cycles, shared or bypassed stages and otherwise invisible state.
    let signals = &block["signals"];
    let mut bits = 0;
    for (output, width) in table(binding, "outputs")? {
        let lane = if b["kind"] == "register" {
            if b["output"] != output.as_str() {
                return Err("E_CONTRACT: expected the declared register output".into());
            }
            b
        } else {
            &b["lanes"][output]
        };
        let data = text(lane, "data")?;
        if binding["inputs"][data] != *width {
            return Err(format!("E_CONTRACT: {output}: wrong input width"));
        }
        let mut name = reference(block, &signals[output]["drive"])?;
        for stage in (1..=latency).rev() {
            if !unused.remove(name) {
                return Err(format!(
                    "E_CONTRACT: {output} stage {stage}: expected a distinct register, got {name}"
                ));
            }
            let stored = &signals[name];
            if stored["domain"] != key.as_str() || stored["width"] != *width {
                return Err(format!("E_CONTRACT: {name}: wrong domain or width"));
            }
            // Node index zero is a valid initializer.
            let init = node(block, &stored["reset_value"])?;
            if init["op"] != "const" || init["value"] != lane["reset_value"] {
                return Err(format!("E_CONTRACT: {name}: wrong reset value"));
            }
            bits += width.as_u64().ok_or("E_CONTRACT: invalid lane width")?;
            name = predecessor(block, name, &stored["next"], b.get("enable"))?;
        }
        if name != data {
            return Err(format!(
                "E_CONTRACT: {output}: expected {data} after tracing {latency} stages, got {name}"
            ));
        }
    }
    if let Some(name) = unused.first() {
        return Err(format!("E_CONTRACT: extra register {name}"));
    }
    if binding["state_bits"] != bits {
        return Err(format!("E_CONTRACT: expected {bits} state bits"));
    }
    Ok(())
}

pub(super) fn contract(
    block: &Value,
    mapping: &Value,
    binding: &Value,
    lang: &str,
) -> Result<Value, String> {
    if !matches!(block["format"].as_str(), Some("xumi-ir-v1" | "xumi-ir-v2"))
        || ["source", "module", "parameters", "at"]
            .iter()
            .any(|&k| block[k].is_null() || block[k] != mapping[k])
    {
        return Err("E_CONTRACT: IR and map disagree".into());
    }
    if ["instances", "memories", "sync_level", "latch"]
        .iter()
        .any(|&k| !block[k].is_null() && !block[k].as_object().is_some_and(Map::is_empty))
        || !table(mapping, "instances")?.is_empty()
    {
        return Err("E_CONTRACT: expected a leaf without storage macros or latches".into());
    }

    let behavior = &binding["behavior"];
    let mut ports = Map::new();
    let mut states = BTreeSet::new();
    let inputs = table(binding, "inputs")?;
    let outputs = table(binding, "outputs")?;
    for (name, signal) in table(block, "signals")? {
        let direction = text(signal, "role")?;
        let expected = match direction {
            "input" => inputs,
            "output" => outputs,
            "register" => {
                states.insert(name.as_str());
                continue;
            }
            "wire" => continue,
            _ => {
                return Err(format!(
                    "E_CONTRACT: {name}: unsupported signal role {direction}"
                ))
            }
        };
        let width = signal["width"]
            .as_u64()
            .filter(|&w| w > 0)
            .ok_or_else(|| format!("E_CONTRACT: {name}: invalid IR width"))?;
        if expected.get(name).and_then(Value::as_u64) != Some(width) {
            return Err(format!(
                "E_CONTRACT: {name}: IR requires {width}-bit {direction}"
            ));
        }
        let pin = &mapping["signals"][name];
        if signal["bits"] != json!({"low":0, "high":width-1})
            || pin["lsb"] != 0
            || pin["msb"] != width - 1
        {
            return Err(format!("E_CONTRACT: {name}: unexpected bit order"));
        }
        let role = if behavior["clock"] == name.as_str() {
            "clock"
        } else if behavior["reset"] == name.as_str() {
            "reset"
        } else {
            "data"
        };
        if signal["port_role"] != role || pin["usage"] != role || pin["role"] != direction {
            return Err(format!("E_CONTRACT: {name}: expected {role} {direction}"));
        }
        let rtl = text(&pin[lang], "name")?;
        if rtl == "physical" {
            return Err("E_CONTRACT: reserved physical instance name conflicts with a port".into());
        }
        ports.insert(name.clone(), Value::from(rtl));
    }
    if ports.len() != inputs.len() + outputs.len() {
        return Err("E_CONTRACT: binding declares ports missing from IR".into());
    }
    match text(behavior, "kind")? {
        "register" | "pipeline" => sequential(block, binding, states)?,
        "combinational" => {
            if !table(block, "domains")?.is_empty()
                || !states.is_empty()
                || binding["state_bits"] != 0
                || binding["latency"] != 0
            {
                return Err("E_CONTRACT: combinational leaf requires zero state bits, zero latency and no clock".into());
            }
            for name in outputs.keys() {
                let expected = behavior["dependencies"][name]
                    .as_array()
                    .ok_or_else(|| format!("E_CONTRACT: missing dependencies for {name}"))?;
                let actual = dependencies(block, &block["signals"][name]["drive"])?;
                if expected.len() != actual.len()
                    || expected
                        .iter()
                        .any(|d| !d.as_str().is_some_and(|n| actual.contains(n)))
                {
                    return Err(format!(
                        "E_CONTRACT: {name}: IR dependencies are {actual:?}"
                    ));
                }
            }
        }
        _ => return Err("E_CONTRACT: unsupported behavior".into()),
    }
    Ok(Value::Object(ports))
}

// A shared definition may have thousands of distinct callers. Resolve timing
// records once for the whole design and keep duplicates visible to the checker.
pub(super) fn clocks(mapping: &Value) -> BTreeMap<&str, Vec<&Value>> {
    let mut by_instance = BTreeMap::<&str, Vec<&Value>>::new();
    if let Some(entries) = mapping["timing"]["clock_bindings"].as_array() {
        for event in entries {
            if let Some(path) = event["instance"].as_str() {
                by_instance.entry(path).or_default().push(event);
            }
        }
    }
    by_instance
}

pub(super) fn instance(
    path: &str,
    definition: &str,
    mapping: &Value,
    binding: &Value,
    lang: &str,
    clocks: &BTreeMap<&str, Vec<&Value>>,
) -> Result<Value, String> {
    let (root, rest) = path
        .split_once('.')
        .ok_or("E_CONTRACT: root is not a library instance")?;
    let mut current = root.to_owned();
    let paths = &mapping["paths"];
    let defs = &mapping["definitions"];
    let mut parent = &defs[text(paths, root)?];
    let mut rtl = vec![text(&parent[lang], "name")?];
    let mut chain = Vec::new();
    for name in rest.split('.') {
        let call = &parent["instances"][name];
        current.push('.');
        current.push_str(name);
        if text(call, "definition")? != text(paths, &current)? {
            return Err(format!("E_CONTRACT: {current}: inconsistent instance"));
        }
        rtl.push(text(&call[lang], "name")?);
        chain.push((parent, call));
        parent = &defs[text(call, "definition")?];
    }
    if paths[path] != definition {
        return Err(format!("E_CONTRACT: {path}: inconsistent definition"));
    }
    rtl.push("physical");
    let (caller, call) = *chain.last().ok_or("E_CONTRACT: empty instance path")?;
    let pins = table(call, "pins")?;
    for (role, key) in [("input", "inputs"), ("output", "outputs")] {
        let expected = table(binding, key)?;
        if pins.values().filter(|p| p["direction"] == role).count() != expected.len()
            || expected
                .keys()
                .any(|k| call["pins"][k]["direction"] != role)
        {
            return Err(format!("E_CONTRACT: {path}: missing {role} connections"));
        }
    }

    // The timing report lists constrained clocks only. Trace actual input pins
    // independently so that missing constraints never erase the clock source.
    let events = clocks.get(path).map_or(&[][..], Vec::as_slice);
    let trace = if let Some(port) = binding["behavior"]["clock"].as_str() {
        let mut net = port;
        for (ancestor, link) in chain.iter().rev() {
            let pin = &link["pins"][net];
            let reference = pin["references"]
                .as_array()
                .filter(|refs| refs.len() == 1)
                .and_then(|refs| refs[0].as_str());
            net = reference
                .filter(|&n| {
                    pin["direction"] == "input" && ancestor["signals"][n]["usage"] == "clock"
                })
                .ok_or_else(|| {
                    format!("E_CONTRACT: {path}: expected direct clock connection to {net}")
                })?;
        }
        match events {
            [event]
                if event["port"] == port
                    && event["definition"] == definition
                    && event["root_port"] == net =>
            {
                (*event).clone()
            }
            [] if mapping["timing"]["unconstrained_clocks"]
                .as_array()
                .is_some_and(|nets| nets.iter().any(|n| n == net)) =>
            {
                json!({"instance":path, "definition":definition, "port":port, "root_port":net,
                        "status":"unconstrained", "sources":[]})
            }
            [] => return Err(format!("E_CONTRACT: {path}: missing clock status")),
            _ => {
                return Err(format!(
                    "E_CONTRACT: {path}: timing and clock connection disagree"
                ))
            }
        }
    } else {
        if !events.is_empty() {
            return Err(format!("E_CONTRACT: {path}: unexpected clock"));
        }
        Value::Null
    };
    Ok(json!({
        "definition":definition, "physical":rtl.join("."),
        "source":caller["source"], "call":call["source"],
        "connections":call["pins"], "clock":trace,
    }))
}

#[cfg(test)]
mod tests {
    use super::*;
    use xumi::project::{Build, Project};

    fn design(sources: &[(&str, &str)]) -> Build {
        let files = sources
            .iter()
            .map(|&(k, code)| (k.to_owned(), code.to_owned()))
            .collect();
        Project::default()
            .build(&files, sources[0].0, &Default::default())
            .unwrap()
    }

    #[test]
    fn check_dependencies_through_wires_and_shared_references() {
        let build = design(&[(
            "logic.xum",
            "module Pair(in a: bit, in b: bit, out x: bit, out y: bit) {
            let mixed = a ^ b
            drive x = mixed | a
            drive y = !b
        }",
        )]);
        let mut block = xumi::dump(&build.root().design);
        let map = build.rtl_map(true, false).unwrap();
        let mapping = &map["definitions"]["Pair"];
        let mut spec = json!({"inputs":{"a":1,"b":1},"outputs":{"x":1,"y":1},"latency":0,
            "state_bits":0,"behavior":{"kind":"combinational","dependencies":{"x":["b","a"],"y":["b"]}}});
        for lang in ["v", "sv"] {
            let ports = contract(&block, mapping, &spec, lang).unwrap();
            assert_eq!(ports, json!({"a":"a","b":"b","x":"x","y":"y"}));
        }
        spec["behavior"]["dependencies"]["y"] = json!(["a"]);
        assert!(contract(&block, mapping, &spec, "v")
            .unwrap_err()
            .contains("y: IR dependencies"));
        spec["behavior"]["dependencies"]["y"] = json!(["b"]);
        block["signals"]["mixed"]["bind"] = json!(999999);
        assert!(contract(&block, mapping, &spec, "v")
            .unwrap_err()
            .contains("invalid IR node"));
    }

    fn enabled() -> Value {
        json!({"inputs":{"clk":1,"data":1,"enable":1,"rst":1},"outputs":{"q":1},
          "latency":1,"state_bits":1,"behavior":{"kind":"register","data":"data","clock":"clk",
            "output":"q","enable":"enable","edge":"rising","reset":"rst","reset_value":0,"polarity":"high"}})
    }

    const REGISTER: &str = include_str!("../../examples/stage54bind/local/SampleReg.xum");

    #[test]
    fn check_reset_priority_edge_and_actual_mux_operands() {
        let spec = enabled();
        let check = |code: &str, spec: &Value| {
            let build = design(&[("reg.xum", code)]);
            let map = build.rtl_map(true, false).unwrap();
            contract(
                &xumi::dump(&build.root().design),
                &map["definitions"]["SampleReg"],
                spec,
                "v",
            )
        };
        check(REGISTER, &spec).unwrap();
        // Physical bindings carry bit patterns; changing a data pin's
        // interpretation must not change the enable, clock or reset contract.
        let signed = REGISTER
            .replace("data: bit", "data: sint[1]")
            .replace("q: bit", "q: sint[1]")
            .replace("stored: bit", "stored: sint[1]");
        check(&signed, &spec).unwrap();
        let flipped = REGISTER.replace("enable ? data : stored", "enable ? stored : data");
        assert!(check(&flipped, &spec)
            .unwrap_err()
            .contains("old-state hold"));
        for (key, value) in [
            ("reset_value", json!(1)),
            ("polarity", json!("low")),
            ("edge", json!("falling")),
        ] {
            let mut wrong = spec.clone();
            wrong["behavior"][key] = value;
            assert!(check(REGISTER, &wrong).unwrap_err().contains("E_CONTRACT"));
        }
    }

    #[test]
    fn verify_falling_low_multibit_register_without_enable() {
        let build = design(&[(
            "d.xum",
            "module D(in ck: clock, in clear: bit, in d: uint[2], out q: uint[2]) {
            sync falling(ck) reset low(clear) {
                reg saved: uint[2] = 3
                next saved = d
                drive q = saved
            }
        }",
        )]);
        let block = xumi::dump(&build.root().design);
        let map = build.rtl_map(false, false).unwrap();
        let spec = json!({"inputs":{"ck":1,"clear":1,"d":2},"outputs":{"q":2},"latency":1,
            "state_bits":2,"behavior":{"kind":"register","data":"d","clock":"ck","edge":"falling",
             "reset":"clear","polarity":"low","reset_value":3,"output":"q"}});
        contract(&block, &map["definitions"]["D"], &spec, "sv").unwrap();
    }

    #[test]
    fn trace_enabled_lanes_backwards_without_sharing_or_skipping_state() {
        let code = "module Pair(in clk: clock, in rst: bit, in en: bit,
            in a: uint[2], in b: uint[2], out x: uint[2], out y: uint[2]) {
            sync rising(clk) reset high(rst) {
                reg first: uint[2] = 0
                reg last: uint[2] = 0
                reg tag: uint[2] = 3
                reg delayed: uint[2] = 3
                next first = en ? a : first
                next last = en ? first : last
                next tag = en ? b : tag
                next delayed = en ? tag : delayed
                drive x = last
                drive y = delayed
            }
        }";
        let spec = json!({"inputs":{"clk":1,"rst":1,"en":1,"a":2,"b":2},
            "outputs":{"x":2,"y":2},"latency":2,"state_bits":8,
            "behavior":{"kind":"pipeline","clock":"clk","edge":"rising","reset":"rst",
            "polarity":"high","priority":"reset","enable":"en",
            "lanes":{"x":{"data":"a","reset_value":0},"y":{"data":"b","reset_value":3}}}});
        let check = |source: &str, declaration: &Value| {
            let build = design(&[("pair.xum", source)]);
            let block = xumi::dump(&build.root().design);
            let map = build.rtl_map(true, false).unwrap();
            for lang in ["v", "sv"] {
                contract(&block, &map["definitions"]["Pair"], declaration, lang)?;
            }
            Ok::<_, String>(())
        };
        check(code, &spec).unwrap();
        for (from, to) in [
            ("rising", "falling"),
            ("high(rst)", "low(rst)"),
            ("reg tag: uint[2] = 3", "reg tag: uint[2] = 2"),
            ("en ? b : tag", "en ? a : tag"),
            ("en ? first : last", "en ? first : tag"),
            ("en ? first : last", "!en ? first : last"),
            ("en ? first : last", "first"),
            ("en ? first : last", "en ? a : last"),
            ("en ? tag : delayed", "en ? first : delayed"),
            ("en ? tag : delayed", "en ? delayed : delayed"),
            ("drive y = delayed", "drive y = tag"),
            ("drive y = delayed", "drive y = last"),
            ("next first = en ? a : first", "let tap = a\n                next first = en ? tap : first"),
            ("next first =", "reg extra: uint[2] = 0\n                next extra = a\n                next first ="),
        ] {
            let err = check(&code.replace(from, to), &spec).unwrap_err();
            assert!(err.starts_with("E_CONTRACT"), "{to}: {err}");
        }
        for latency in [1, 3] {
            let mut other = spec.clone();
            other["latency"] = json!(latency);
            other["state_bits"] = json!(4 * latency);
            assert!(check(code, &other).unwrap_err().starts_with("E_CONTRACT"));
        }
    }

    #[test]
    fn falling_pipeline_with_no_enable_uses_direct_updates() {
        let build = design(&[(
            "delay.xum",
            "module Delay(in ck: clock, in clear: bit, in d: bit, out q: bit) {
            sync falling(ck) reset low(clear) {
                reg first: bit = 1
                reg middle: bit = 1
                reg last: bit = 1
                next first = d
                next middle = first
                next last = middle
                drive q = last
            }
        }",
        )]);
        let block = xumi::dump(&build.root().design);
        let map = build.rtl_map(false, false).unwrap();
        let spec = json!({"inputs":{"ck":1,"clear":1,"d":1},"outputs":{"q":1},"latency":3,
            "state_bits":3,"behavior":{"kind":"pipeline","clock":"ck","edge":"falling",
            "reset":"clear","priority":"reset","polarity":"low",
            "lanes":{"q":{"data":"d","reset_value":1}}}});
        contract(&block, &map["definitions"]["Delay"], &spec, "sv").unwrap();
    }

    #[test]
    fn verify_physical_path_and_clock_trace_even_without_a_period() {
        for period in ["", " @period(20ns)"] {
            let top = format!(
                "module Top(in tick: clock{period}, in rst: bit, in a: bit, out q: bit) {{
                sync rising(tick) reset high(rst) {{
                    inst lane = Lane(clk = tick, rst = rst, enable = a, data = a)
                    drive q = lane.q
                }}
            }}"
            );
            let build = design(&[
                ("top.xum", &top),
                (
                    "lane.xum",
                    include_str!("../../examples/stage54bind/local/Lane.xum"),
                ),
                ("reg.xum", REGISTER),
            ]);
            let mut map = build.rtl_map(true, false).unwrap();
            let check = |m: &Value| {
                instance(
                    "Top.lane.stage",
                    "SampleReg",
                    m,
                    &enabled(),
                    "sv",
                    &clocks(m),
                )
            };
            let site = check(&map).unwrap();
            assert_eq!(site["physical"], "Top.lane.stage.physical");
            assert_eq!(site["source"], "lane.xum");
            assert_eq!(site["clock"]["root_port"], "tick");
            assert_eq!(
                site["clock"]["status"] == "unconstrained",
                period.is_empty()
            );
            map["definitions"]["Top"]["instances"]["lane"]["pins"]["clk"]["references"] =
                json!(["a"]);
            assert!(check(&map).unwrap_err().contains("direct clock"));
        }
    }
}
