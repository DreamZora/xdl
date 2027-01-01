//! Elaborate the exact path selected by the project. Component names are
//! ordinary imports; only the explicitly requested port conventions matter.
mod payload;
mod render;

use payload::{Endpoint, Payload};

use super::{identifier, snapshot, verify, DesignArgs, Snapshot};
use crate::commands::resources;
use serde::Deserialize;
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Path {
    top: String,
    chain: Chain,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Chain {
    width: Option<usize>,
    payload: Option<Endpoint>,
    #[serde(default)]
    mode: ResetMode,
    clock: String,
    reset: String,
    output_clock: Option<String>,
    output_reset: Option<String>,
    max_state: u64,
    steps: Vec<Step>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Step {
    name: String,
    component: String,
    max_state: u64,
    lanes: Option<usize>,
    #[serde(default)]
    crossing: bool,
    width_param: Option<String>,
    #[serde(default)]
    params: BTreeMap<String, u64>,
    #[serde(default)]
    zero: BTreeMap<String, usize>,
}

#[derive(Deserialize, Default, PartialEq)]
#[serde(rename_all = "snake_case")]
enum ResetMode {
    #[default]
    Sync,
    AsyncSync,
}

impl ResetMode {
    fn name(&self) -> &'static str {
        match self {
            Self::Sync => "sync",
            Self::AsyncSync => "async_sync",
        }
    }
}

struct Layout {
    word: usize,
    named: Option<Payload>,
    merge: Option<usize>,
    crossing: Option<usize>,
    lanes: usize,
    payload: usize,
}

impl Layout {
    fn before_merge(&self, i: usize) -> bool {
        self.merge.is_some_and(|m| i < m)
    }

    fn copies(&self, i: usize) -> usize {
        if self.before_merge(i) {
            self.lanes
        } else {
            1
        }
    }

    fn width(&self, i: usize) -> usize {
        if self.merge == Some(i) {
            self.word
        } else {
            self.payload
        }
    }

    fn type_name(&self, i: usize) -> String {
        match &self.named {
            None => format!("uint[{}]", self.width(i)),
            Some(_) if self.merge.is_some() && self.merge != Some(i) => "Beat".into(),
            Some(payload) => payload.name().into(),
        }
    }

    fn instance(&self, chain: &Chain, i: usize, lane: usize) -> String {
        let name = &chain.steps[i].name;
        if self.before_merge(i) {
            format!("{name}_{lane}")
        } else {
            name.clone()
        }
    }

    fn domain(&self, i: usize) -> &'static str {
        if self.crossing.is_some_and(|x| i > x) {
            "rx"
        } else {
            "tx"
        }
    }
}

impl Path {
    fn parse(spec: Value) -> Result<Self, String> {
        if !spec["chain"].is_object()
            || spec["chain"]["steps"]
                .as_array()
                .is_none_or(|s| s.iter().any(|v| !v.is_object()))
        {
            return Err("expected chain with an array of step objects".into());
        }
        let chain = &spec["chain"];
        if chain.get("width").is_some() == chain.get("payload").is_some()
            || chain.get("payload").is_some_and(|p| !p.is_object())
        {
            return Err(
                "expected exactly one of chain.width or chain.payload (an endpoint)".into(),
            );
        }
        let path: Path = serde_json::from_value(spec).map_err(|e| format!("chain: {e}"))?;
        if !identifier(&path.top) {
            return Err(format!("invalid top {:?}", path.top));
        }
        Ok(path)
    }

    fn label(&self) -> String {
        format!("{}.src -> {}.dst", self.top, self.top)
    }
}

impl Chain {
    fn layout(&self, file: &str) -> Result<Layout, String> {
        let mut names = BTreeSet::from([
            "src",
            "dst",
            "last",
            "grant",
            "tx",
            "rx",
            "Lanes",
            "Ports",
            "Link",
            "lane_words",
        ]);
        for name in [
            Some(&self.clock),
            Some(&self.reset),
            self.output_clock.as_ref(),
            self.output_reset.as_ref(),
        ]
        .into_iter()
        .flatten()
        {
            if !identifier(name) || !names.insert(name) {
                return Err(format!("invalid or duplicate clock/reset {name:?}"));
            }
        }
        if self.steps.is_empty() || self.width == Some(0) {
            return Err("expected positive width and at least one explicit step".into());
        }
        let mut merge = None;
        let mut crossing = None;
        let mut lanes = 1;
        for (i, step) in self.steps.iter().enumerate() {
            let here = format!("chain/steps/{i} ({})", step.name);
            if !identifier(&step.name)
                || !names.insert(&step.name)
                || !xumi::project::valid_library_key(&step.component)
                || !step.component.contains('.')
            {
                return Err(format!(
                    "{here}: expected unique name and library.component"
                ));
            }
            if self.payload.is_some() && step.width_param.is_some() {
                return Err(format!(
                    "{here}: width_param would erase the named payload; use a T parameter"
                ));
            }
            let width_key = step.width_param.as_deref().unwrap_or("T");
            if !identifier(width_key)
                || step.params.contains_key(width_key)
                || step.params.keys().any(|key| !identifier(key))
                || step.zero.iter().any(|(key, w)| !identifier(key) || *w == 0)
            {
                return Err(format!(
                    "{here}: invalid parameter, duplicate width or invalid zero pin"
                ));
            }
            if let Some(n) = step.lanes {
                if n == 0
                    || merge.replace(i).is_some()
                    || step.crossing
                    || width_key == "N"
                    || step.params.contains_key("N")
                {
                    return Err(format!(
                        "{here}: one positive lane count at a local arbiter; N follows lanes"
                    ));
                }
                lanes = n;
            }
            if step.crossing && crossing.replace(i).is_some() {
                return Err(format!("{here}: expected one crossing between domains"));
            }
        }
        if self.mode == ResetMode::AsyncSync {
            if crossing.is_none() || self.output_clock.is_none() || self.output_reset.is_some() {
                return Err(
                    "async_sync requires a crossing, output_clock and one shared reset".into(),
                );
            }
        } else if self.output_clock.is_some() != crossing.is_some()
            || self.output_reset.is_some() != crossing.is_some()
        {
            return Err(
                "a crossing and independent output_clock/output_reset must be specified together"
                    .into(),
            );
        }
        let named = self
            .payload
            .as_ref()
            .map(|p| p.resolve(file))
            .transpose()
            .map_err(|e| format!("chain/payload: {e}"))?;
        let word = match (&named, self.width) {
            (Some(p), None) => p.width(),
            (None, Some(w)) => w,
            _ => return Err("expected a positive width or named payload".into()),
        };
        let payload = word.saturating_add(usize::from(merge.is_some()));
        let instances = self
            .steps
            .len()
            .saturating_add(merge.unwrap_or(0).saturating_mul(lanes - 1));
        if instances > 16_384 || payload.saturating_mul(lanes.max(instances)) > 64 << 20 {
            return Err("chain exceeds 16384 instances or 64 Mbit wiring workload".into());
        }
        Ok(Layout {
            named,
            word,
            merge,
            crossing,
            lanes,
            payload,
        })
    }
}

fn evaluate(
    path: &Path,
    layout: &Layout,
    contract: &Value,
    file: &str,
    snap: &Snapshot,
) -> Result<Value, String> {
    let top = &path.top;
    let chain = &path.chain;
    let ir = &snap.ir;
    let mut report = verify(contract, file, ir, &snap.mapping)?;
    let inventory = resources::inventory(&snap.build, &snap.mapping, ir)?;
    let parent = &ir["definitions"][top];
    // Declaring a second clock in a file is not a crossing. Check both
    // external domains, including the actual reset and sampling edge.
    for (end, clock, reset) in [
        ("src", &chain.clock, &chain.reset),
        (
            "dst",
            chain.output_clock.as_ref().unwrap_or(&chain.clock),
            chain.output_reset.as_ref().unwrap_or(&chain.reset),
        ),
    ] {
        for field in ["data", "valid", "ready"] {
            let name = format!("{end}.{field}");
            let pin = parent["interface_pins"]
                .as_object()
                .and_then(|pins| pins.iter().find(|(_, pin)| pin["path"] == name))
                .map(|(name, _)| name)
                .ok_or_else(|| format!("{top}.{name}: expected an interface field"))?;
            let entry = &parent["signals"][pin];
            let domain = entry["domain"].as_str().unwrap_or("");
            let actual = &parent["domains"][domain];
            if actual["clock"] != *clock
                || actual["edge"] != "rising"
                || actual["reset"]["signal"] != *reset
                || actual["reset"]["mode"] != chain.mode.name()
                || actual["reset"]["active_high"] != true
            {
                return Err(format!(
                    "{top}.{name}: expected rising({clock}) reset {} high({reset}), got {actual}",
                    chain.mode.name()
                ));
            }
        }
    }
    let mut state = BTreeMap::<&str, u64>::new();
    for (name, def) in inventory["paths"].as_object().unwrap() {
        if let Some((_, rest)) = name.split_once('.') {
            let instance = rest.split('.').next().unwrap();
            *state.entry(instance).or_default() += inventory["definitions"][def.as_str().unwrap()]
                ["local"]["state_bits"]
                .as_u64()
                .ok_or("state count too large")?;
        }
    }
    let mut stages = Vec::new();
    for (i, step) in chain.steps.iter().enumerate() {
        let mut bits = 0;
        let mut paths = Vec::new();
        for lane in 0..layout.copies(i) {
            let name = layout.instance(chain, i, lane);
            let point = format!("{top}.{name}");
            let cost = state
                .remove(name.as_str())
                .ok_or_else(|| format!("{point}: missing stage"))?;
            bits += cost;
            let def = &parent["instances"][&name]["definition"];
            let unit = &ir["definitions"][def.as_str().unwrap()];
            for (pin, signal) in unit["signals"].as_object().unwrap() {
                if signal["direction"] == "input" {
                    let key = unit["interface_pins"][pin]["path"].as_str().unwrap_or(pin);
                    let input = format!("{point}.{key}");
                    if report["checked"].get(&input).is_none() {
                        return Err(format!("{input}: missing input contract"));
                    }
                }
            }
            let actual = unit["module"]
                .as_str()
                .unwrap()
                .replace("$$", ".")
                .replace('$', ".");
            if actual != step.component {
                return Err(format!(
                    "{point}: expected {}, got {actual}",
                    step.component
                ));
            }
            for (key, num) in step.values(layout.width(i)) {
                let actual = &unit["parameters"][&key];
                if *actual != num {
                    return Err(format!("{point}.{key}: expected {num}, got {actual}"));
                }
            }
            if layout.named.is_some() {
                let kind = if layout.merge.is_some() && layout.merge != Some(i) {
                    "beat"
                } else {
                    "item"
                };
                let ty = &unit["type_parameters"]["T"];
                let expected = &contract["payloads"]["types"][kind];
                if ty != expected {
                    return Err(format!("{point}.T: expected {expected}, got {ty}"));
                }
            } else if step.width_param.is_none() {
                let expected = layout.type_name(i);
                let ty = &unit["type_parameters"]["T"]["type"];
                if *ty != expected {
                    return Err(format!("{point}.T: expected {expected}, got {ty}"));
                }
            }
            paths.push(
                json!({"path":point,"definition":def,"source":unit["source"],"state_bits":cost}),
            );
        }
        if bits > step.max_state {
            return Err(format!(
                "{top}.{}.src -> {top}.{}.dst: {bits} state bits exceed budget {}",
                step.name, step.name, step.max_state
            ));
        }
        stages.push(json!({"origin":format!("#/chain/steps/{i}"),"name":step.name,"component":step.component,
            "from":layout.domain(i),"to":layout.domain(i+1),"instances":paths,"state_bits":bits,"max_state":step.max_state}));
    }
    if let Some(extra) = state.keys().next() {
        return Err(format!("{top}.{extra}: unexpected instance"));
    }
    let bits = &inventory["estimate"]["state_bits"];
    if bits.as_u64().is_none_or(|n| n > chain.max_state) {
        return Err(format!(
            "{bits} state bits exceed budget {}",
            chain.max_state
        ));
    }
    report["chain"] =
        json!({"steps":stages,"max_state":chain.max_state,"estimate":inventory["estimate"]});
    if let Some(payload) = &layout.named {
        report["chain"]["payload"] = payload.metadata.clone();
    }
    Ok(report)
}

impl Step {
    fn values(&self, width: usize) -> BTreeMap<String, u64> {
        let mut values = self.params.clone();
        if let Some(n) = self.lanes {
            values.insert("N".into(), n as u64);
        }
        if let Some(key) = &self.width_param {
            values.insert(key.clone(), width as u64);
        }
        values
    }
}

pub(super) fn check(spec: Value, file: &str, snapshot: &mut Snapshot) -> Result<Value, String> {
    let path = Path::parse(spec)?;
    let mut check = || {
        let layout = path.chain.layout(file)?;
        let (_, contract) = render::generate(&path, &layout)?;
        let report = evaluate(&path, &layout, &contract, file, snapshot)?;
        if let Some(payload) = layout.named {
            snapshot.notices.extend(payload.notices);
        }
        Ok::<_, String>(report)
    };
    check().map_err(|e| format!("{}: {e}", path.label()))
}

pub(super) fn plan(
    spec: Value,
    file: &str,
    choice: Option<&str>,
    design: DesignArgs,
) -> Result<(Value, Vec<String>), String> {
    let path = Path::parse(spec)?;
    let plan = || {
        if choice.is_some_and(|name| name != "chain") {
            return Err("expected explicit choice chain".to_owned());
        }
        let layout = path.chain.layout(file)?;
        let (source, contract) = render::generate(&path, &layout)?;
        let mut snap = snapshot(&format!("{}.xum", path.top), Some(&source), design)?;
        let report = evaluate(&path, &layout, &contract, "<chain>", &snap)?;
        if let Some(payload) = layout.named {
            snap.notices.extend(payload.notices);
        }
        if choice.is_some() {
            return Ok((Value::String(source), snap.notices));
        }
        let mut result = json!({"top":path.top,"candidates":[{"choice":"chain","estimate":report["chain"]["estimate"],
            "steps":report["chain"]["steps"],"contract":contract}],"rejected":[]});
        if let Some(payload) = report["chain"].get("payload") {
            result["candidates"][0]["payload"] = payload.clone();
        }
        Ok((result, snap.notices))
    };
    plan().map_err(|e| format!("{}: no matching chain: {e}", path.label()))
}
