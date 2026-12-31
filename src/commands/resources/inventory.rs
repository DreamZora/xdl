//! Inspect each specialization once, then charge its local state once per path.
use serde_json::{json, Map, Value};
use std::collections::BTreeMap;
use xumi::ir::{Design, Role};
use xumi::project::Build;
use xumi::Span;

// A single bank fits in usize; sums across many instances need not.
#[derive(Default)]
struct Counts {
    register_bits: u128,
    synchronizer_bits: u128,
    reset_release_bits: u128,
    latch_bits: u128,
    storage_bits: u128,
    read_register_bits: u128,
    banks: u128,
    write_ports: u128,
}

impl Counts {
    fn add(&mut self, local: &Self) {
        self.register_bits += local.register_bits;
        self.synchronizer_bits += local.synchronizer_bits;
        self.reset_release_bits += local.reset_release_bits;
        self.latch_bits += local.latch_bits;
        self.storage_bits += local.storage_bits;
        self.read_register_bits += local.read_register_bits;
        self.banks += local.banks;
        self.write_ports += local.write_ports;
    }

    fn report(&self) -> Value {
        let state = self.register_bits
            + self.synchronizer_bits
            + self.reset_release_bits
            + self.latch_bits
            + self.storage_bits
            + self.read_register_bits;
        json!({
            "register_bits":self.register_bits, "synchronizer_bits":self.synchronizer_bits,
            "reset_release_bits":self.reset_release_bits, "latch_bits":self.latch_bits,
            "storage_bits":self.storage_bits, "read_register_bits":self.read_register_bits,
            "state_bits":state, "banks":self.banks, "read_ports":self.banks,
            "write_ports":self.write_ports,
        })
    }
}

fn memory(bank: &Value, loc: &Value, signals: &Value) -> Option<Value> {
    let read = &bank["read"];
    let write = &bank["write"];
    let fields = [
        "kind",
        "domain",
        "width",
        "depth",
        "address_width",
        "image",
        "initial_sha256",
    ];
    if fields.iter().any(|k| bank[k] != loc[k])
        || ["mode", "latency", "result"]
            .iter()
            .any(|k| read[k] != loc["read"][k])
        || write.is_null() != loc["write"].is_null()
    {
        return None;
    }
    // IR pins hold local expression IDs, whereas the map records source
    // positions and references. Check presence, not equality of the two.
    for (port, pins) in [
        ("read", &["address", "enable"][..]),
        ("write", &["address", "enable", "data", "mask"][..]),
    ] {
        if !bank[port].is_null()
            && (bank[port]["at"] != loc[port]["source"]
                || pins
                    .iter()
                    .any(|k| bank[port][k].is_null() != loc[port][k].is_null()))
        {
            return None;
        }
    }
    let mut item = json!({
        "at":bank["at"], "read_at":read["at"], "read_domain":signals[read["result"].as_str()?]["domain"],
        "mode":read["mode"], "latency":read["latency"], "read_enable":!read["enable"].is_null(),
        "writable":!write.is_null(), "write_at":write["at"], "masked":!write["mask"].is_null(),
    });
    for key in fields {
        item[key] = bank[key].clone();
    }
    Some(item)
}

fn inspect(
    design: &Design,
    unit: &Value,
    mapped: &Value,
    lines: &[&str],
) -> Result<(Counts, Value), String> {
    let bad = |name: &str| {
        format!(
            "E_STALE_MAP: inconsistent resource {}.{name}",
            design.module
        )
    };
    if ["module", "source", "parameters", "at", "interface_pins"]
        .iter()
        .any(|key| unit[key] != mapped[key])
        || ["instances", "memories"].iter().any(|key| {
            unit[key].as_object().map_or(0, Map::len) != mapped[key].as_object().map_or(0, Map::len)
        })
    {
        return Err(bad("definition"));
    }
    let site = |name: &str, at: Span, loc: &Value| -> Result<(), String> {
        // Columns count Unicode scalar values. Generated names refer to
        // the original channel or loop declaration, not the expanded token.
        let line = lines.get(at.line - 1).ok_or_else(|| bad(name))?;
        let len = at.end_column - at.column;
        let text: String = line.chars().skip(at.column - 1).take(len).collect();
        // A flattened latch output points at its endpoint in the header.
        let token = unit["interface_pins"][name]["path"]
            .as_str()
            .and_then(|p| p.split_once('.'))
            .map_or(name, |(endpoint, _)| endpoint);
        if loc["source"] != json!(at)
            || len == 0
            || text.chars().count() != len
            || (!name.contains('$') && text != token)
        {
            return Err(bad(name));
        }
        Ok(())
    };
    let mut items = Map::new();
    let mut counts = Counts::default();
    for s in &design.signals {
        let width = s.ty.width();
        let loc = &mapped["signals"][&s.name];
        let (kind, role) = match s.role {
            Role::Reg { .. } => {
                counts.register_bits += width as u128;
                ("reg", "reg")
            }
            Role::Output { .. } if design.latch.is_some() => {
                counts.latch_bits += width as u128;
                ("latch", "output")
            }
            Role::SyncLevel { .. } => {
                counts.synchronizer_bits += 2 * width as u128;
                ("sync", "sync_level")
            }
            _ => continue,
        };
        let mut record = |name: &str, pin: &Value, role: &str| -> Result<(), String> {
            site(name, s.at, pin)?;
            if pin["role"] != role
                || pin["lsb"] != 0
                || pin["msb"] != width - 1
                || unit["signals"][name]["width"] != width
            {
                return Err(bad(name));
            }
            items.insert(
                name.into(),
                json!({"kind":kind,"width":width,"at":s.at,"domain":s.domain}),
            );
            Ok(())
        };
        record(&s.name, loc, role)?;
        if matches!(s.role, Role::SyncLevel { .. }) {
            let first = loc["synchronizer"]["stages"][0]
                .as_str()
                .ok_or_else(|| bad(&s.name))?;
            record(first, &mapped["generated"][first], "sync_meta")?;
        }
    }
    // Only the owner emits a release chain. Children consume its private
    // reset pin and a purely combinational domain needs no chain at all.
    let domains = mapped.get("domains").unwrap_or(&unit["domains"]);
    let generated = mapped["generated"]
        .as_object()
        .ok_or_else(|| bad("generated"))?;
    let mut resets = generated.values().filter(|p| p["role"] == "reset").count();
    for (name, pin) in generated {
        if pin["role"] != "release" {
            continue;
        }
        let width = pin["msb"].as_u64().ok_or_else(|| bad(name))? + 1;
        resets = resets.checked_sub(1).ok_or_else(|| bad(name))?;
        if pin["lsb"] != 0
            || !domains.as_object().unwrap().values().any(|domain| {
                domain["at"] == pin["source"] && domain["reset"]["release_stages"] == width
            })
        {
            return Err(bad(name));
        }
        counts.reset_release_bits += u128::from(width);
        items.insert(
            name.clone(),
            json!({"kind":"release","width":width,"at":pin["source"]}),
        );
    }
    if resets != 0 {
        return Err(bad("release"));
    }
    for m in &design.memories {
        let loc = &mapped["memories"][&m.name];
        site(&m.name, m.at, loc)?;
        let item = memory(&unit["memories"][&m.name], loc, &unit["signals"])
            .ok_or_else(|| bad(&m.name))?;
        counts.banks += 1;
        counts.write_ports += u128::from(m.write.is_some());
        counts.storage_bits += m.width as u128 * m.depth as u128;
        if item["latency"] == 1 {
            counts.read_register_bits += m.width as u128;
        }
        items.insert(m.name.clone(), item);
    }
    let mut children = Map::new();
    for call in &design.instances {
        let loc = &mapped["instances"][&call.name];
        site(&call.name, call.at, loc)?;
        if loc["definition"] != call.definition {
            return Err(bad(&call.name));
        }
        children.insert(
            call.name.clone(),
            json!({"definition":call.definition, "at":call.at}),
        );
    }
    let mut definition = json!({
        "module":design.module, "parameters":unit["parameters"], "source":design.source,
        "at":design.at, "local":counts.report(),
    });
    definition["items"] = Value::Object(items);
    definition["children"] = Value::Object(children);
    Ok((counts, definition))
}

pub(crate) fn inventory(build: &Build, map: &Value, ir: &Value) -> Result<Value, String> {
    if map["top"] != build.top
        || ir["top"] != build.top
        || map["definitions"].as_object().map(Map::len) != Some(build.definitions.len())
    {
        return Err("E_STALE_MAP: inconsistent resource hierarchy".into());
    }
    let sources: BTreeMap<_, Vec<_>> = build
        .source_files()
        .map(|(path, text)| (path, text.lines().collect()))
        .collect();
    let mut definitions = Map::new();
    let mut local = BTreeMap::new();
    for (key, def) in &build.definitions {
        let (counts, record) = inspect(
            &def.design,
            &ir["definitions"][key],
            &map["definitions"][key],
            &sources[def.design.source.as_str()],
        )?;
        definitions.insert(key.clone(), record);
        local.insert(key, counts);
    }

    // The compiler can omit the optional path index on large maps. Traverse
    // the checked instance edges, within the expansion bound used by diff.
    let mut paths = Map::new();
    let mut total = Counts::default();
    let mut pending = vec![(build.top.clone(), &build.top)];
    while let Some((path, key)) = pending.pop() {
        total.add(&local[key]);
        for call in &build.definitions[key].design.instances {
            pending.push((format!("{path}.{}", call.name), &call.definition));
        }
        paths.insert(path, json!(key));
    }
    let paths = Value::Object(paths);
    if !map["paths"].is_null() && map["paths"] != paths {
        return Err("E_STALE_MAP: inconsistent instance paths".into());
    }
    let mut report = json!({"estimate":total.report()});
    report["definitions"] = Value::Object(definitions);
    report["paths"] = paths;
    Ok(report)
}

#[cfg(test)]
mod tests {
    use super::*;
    use xumi::project::Project;

    fn compile(source: &str) -> Build {
        let files = BTreeMap::from([("unit.xum".into(), source.into())]);
        Project::default()
            .build(&files, "unit.xum", &Default::default())
            .unwrap()
    }

    #[test]
    fn inconsistent_bank_pin_is_not_an_unmasked_write() {
        let build = compile(include_str!("../../../examples/storage/ram.xum"));
        let mut map = build.netmap(true).unwrap();
        map["definitions"]["Ram"]["memories"]["cells"]["write"]["mask"] = Value::Null;
        let error = inventory(&build, &map, &build.dump()).unwrap_err();
        assert!(error.contains("Ram.cells"), "{error}");
    }

    #[cfg(feature = "interfaces")]
    #[test]
    fn latch_pin_points_to_its_unflattened_endpoint() {
        let build = compile(
            "module Tap(in gate:bit,in d:bit,source bus:Bounds) {
                interface Bounds { out q:bit }
                latch high(gate){ follow bus.q=d }
            }",
        );
        let report = inventory(&build, &build.netmap(true).unwrap(), &build.dump()).unwrap();
        assert_eq!(
            report["definitions"]["Tap"]["items"]["bus_q"]["kind"],
            "latch"
        );
    }
}
