//! Compare saved physical results without running either solver. A site
//! or switch ID has meaning only in the single verified device supplied here.
use super::{
    digest,
    inspect::{self, report},
    load, Description, HELP,
};
use crate::commands::contracts::decode_report;
use serde_json::{json, Value};
use std::{
    collections::{BTreeMap, BTreeSet},
    fs,
    path::Path,
};
use xumi::fabric::{encode, joint, pir::Fabric, Circuit, Layout, PinMap, Wire};

type Hop = (Wire, usize);

struct Bundle {
    summary: Value,
    circuit: Circuit,
    layout: Layout,
    image: Vec<u8>,
}

fn artifact(dir: &Path, report: &Value, file: &str, identity: &str) -> Result<Vec<u8>, String> {
    let bytes = fs::read(dir.join(file)).map_err(|e| format!("{file}: {e}"))?;
    if report[identity] != digest(&bytes) {
        return Err(format!("{file} does not match {identity}"));
    }
    Ok(bytes)
}

impl Bundle {
    fn read(dir: &Path, desc: &Description, id: &str, fabric: &Fabric<'_>) -> Result<Self, String> {
        let raw =
            fs::read_to_string(dir.join("report.json")).map_err(|e| format!("report.json: {e}"))?;
        let receipt = decode_report(&raw)?;
        let (mut summary, disabled) = report::implemented(&receipt)?;
        let dev = &desc.device;
        let data = &receipt["data_sha256"];
        // A source and a recompiled package bind the same original bytes.
        let same = if desc.bindings.is_null() {
            data["device.json"] == id && data["switches.bin"] == dev.switches_sha256
        } else {
            data["device.toml"] == id
        };
        if !same
            || receipt["part"] != dev.part
            || receipt["package"] != dev.package
            || receipt["revision"] != dev.revision
        {
            return Err("different device data or revision".into());
        }
        let parse = |name, key| {
            let bytes = artifact(dir, &receipt, name, key)?;
            let text = std::str::from_utf8(&bytes).map_err(|e| e.to_string())?;
            decode_report(text)
        };
        let circuit: Circuit = serde_json::from_value(parse("circuit.json", "circuit_sha256")?)
            .map_err(|e| format!("circuit.json: {e}"))?;
        let layout: Layout = serde_json::from_value(parse("layout.json", "layout_sha256")?)
            .map_err(|e| format!("layout.json: {e}"))?;
        let image = artifact(dir, &receipt, "image.bit", "image_sha256")?;
        let pins: PinMap =
            serde_json::from_value(receipt["pins"].clone()).map_err(|e| format!("pins: {e}"))?;
        let mut counts = BTreeMap::new();
        let mut names = BTreeSet::new();
        for cell in &circuit.cells {
            if cell.name.is_empty() || !names.insert(&cell.name) {
                return Err(format!("missing or duplicate cell {:?}", cell.name));
            }
            *counts.entry(&cell.kind).or_insert(0usize) += 1;
        }
        let switches = layout.routes.values().map(Vec::len).sum::<usize>();
        if receipt["resources"] != json!(counts)
            || receipt["switches"] != switches
            || receipt["image_bytes"] != image.len()
        {
            return Err("report counts do not match delivery".into());
        }
        let board = fabric.with_disabled_switches(&disabled)?;
        let bits =
            dev.configure_indexed(&desc.graph, &circuit, &pins, &layout, board.incoming())?;
        if !desc.bindings.is_null() {
            joint::verify_bits(&circuit, dev, &desc.graph, &layout, &desc.bindings, &bits)?;
        }
        if encode::encode(&bits, &dev.recipe)? != image {
            return Err("image.bit differs from the reconstructed configuration".into());
        }
        // Keep only the selected profile, not the complete ranking twice.
        summary["profile"] = summary["selection"]["profile"].clone();
        summary.as_object_mut().unwrap().remove("selection");
        Ok(Self {
            summary,
            circuit,
            layout,
            image,
        })
    }

    fn selected(&self, scope: Option<&str>) -> BTreeMap<&str, usize> {
        self.circuit
            .cells
            .iter()
            .enumerate()
            .filter_map(|(index, c)| {
                let name = c.name.as_str();
                // Anonymous logic is compared at its physical location, never
                // by its process-local $lut or $product serial.
                if name.starts_with('$')
                    || scope.is_some_and(|path| {
                        !name
                            .strip_prefix(path)
                            .is_some_and(|tail| tail.starts_with('.'))
                    })
                {
                    return None;
                }
                Some((name, index))
            })
            .collect()
    }

    fn position(&self, desc: &Description, index: usize) -> Value {
        let cell = &self.circuit.cells[index];
        let site = self.layout.sites[index];
        json!({"kind":cell.kind,"site_id":site,"site":desc.device.sites[site].name})
    }

    fn locations(&self) -> BTreeMap<usize, usize> {
        self.layout
            .sites
            .iter()
            .enumerate()
            .map(|(i, &site)| (site, i))
            .collect()
    }

    fn switches(&self) -> BTreeSet<Hop> {
        self.layout.routes.values().flatten().copied().collect()
    }
}

pub(super) fn run(args: &[String]) -> Result<Value, String> {
    let (dir, left, right, scope) = match args {
        [dir, a, b] => (dir, a, b, None),
        [dir, a, b, flag, path] if flag == "--instance" && !path.split('.').any(str::is_empty) => {
            (dir, a, b, Some(path.as_str()))
        }
        _ => return Err(format!("expected two delivery directories\n{HELP}")),
    };
    let (desc, _, id) = load(Path::new(dir))?;
    let fabric = Fabric::from_description(&desc);
    let read = |path: &str| {
        Bundle::read(Path::new(path), &desc, &id, &fabric).map_err(|e| format!("{path}: {e}"))
    };
    let a = read(left)?;
    let b = read(right)?;
    if a.summary["top"] != b.summary["top"] {
        return Err("different top modules".into());
    }
    let old = a.selected(scope);
    let new = b.selected(scope);
    let mut cells = Vec::new();
    for name in old
        .keys()
        .chain(new.keys())
        .copied()
        .collect::<BTreeSet<_>>()
    {
        let before = old.get(name).map(|&i| a.position(&desc, i));
        let after = new.get(name).map(|&i| b.position(&desc, i));
        cells.push(json!({"name":name,"before":before,"after":after,"changed":before!=after}));
    }
    if let Some(path) = scope {
        if cells.is_empty() {
            return Err(format!("no named cells in instance {path:?}"));
        }
    }
    let changed = a.image.iter().zip(&b.image).filter(|(x, y)| x != y).count()
        + a.image.len().abs_diff(b.image.len());
    let mut result = json!({
        "status":"ok","instance":scope,"cells":cells,"before":a.summary,"after":b.summary,
        "image":{"changed_bytes":changed,"before_bytes":a.image.len(),"after_bytes":b.image.len()},
        "scope":"physical"
    });
    if scope.is_none() {
        let old = a.locations();
        let new = b.locations();
        let mut changes = Vec::new();
        for site in old
            .keys()
            .chain(new.keys())
            .copied()
            .collect::<BTreeSet<_>>()
        {
            let first = old.get(&site).map(|&i| &a.circuit.cells[i]);
            let last = new.get(&site).map(|&i| &b.circuit.cells[i]);
            let flips = first.zip(last).map(|(x, y)| {
                x.params
                    .iter()
                    .zip(&y.params)
                    .filter(|(x, y)| x != y)
                    .count()
            });
            if flips == Some(0) {
                continue;
            }
            changes.push(
                json!({"site":desc.device.sites[site].name,"before":first.map(|x|&x.name),
                "after":last.map(|x|&x.name),"changed_parameter_bits":flips}),
            );
        }
        result["sites"] = changes.into();
        let old = a.switches();
        let new = b.switches();
        let mut labels = BTreeMap::new();
        for edge in inspect::entries(&desc.bindings["switches"]) {
            let hop = (
                edge["from"].as_u64().unwrap() as Wire,
                edge["index"].as_u64().unwrap() as usize,
            );
            if old.contains(&hop) != new.contains(&hop) {
                labels.insert(hop, &edge["name"]);
            }
        }
        let label = |hop: &Hop| labels.get(hop).map_or_else(|| json!(hop), |s| (*s).clone());
        result["switches"] = json!({
            "removed":old.difference(&new).map(label).collect::<Vec<_>>(),
            "added":new.difference(&old).map(label).collect::<Vec<_>>()
        });
    }
    Ok(result)
}
