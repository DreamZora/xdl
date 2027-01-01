//! A physical profile binds a checked extension recipe to its public products.
//! Names come from the locked package, never from a previous run's receipt.
use crate::extensions::tasks::{Selection, Step};
use serde::Deserialize;
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};
use std::path::Path;

const ROLES: [&str; 11] = [
    "synthesis",
    "route",
    "routing",
    "image",
    "decode",
    "roundtrip",
    "restoration",
    "timing",
    "mapped_replay",
    "routed_replay",
    "decoded_replay",
];

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(in crate::commands) struct Profile {
    format: String,
    pub part: String,
    pub package: String,
    device: String,
    primitive: String,
    toolchain: String,
    frequency_mhz: Option<u32>,
    clocks: Option<usize>,
    readback: Option<String>,
    pub coverage: Option<String>,
    pub artifacts: BTreeMap<String, String>,
    #[serde(default)]
    checks: Vec<Check>,
    #[serde(default)]
    matches: Vec<Count>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Check {
    file: String,
    pointer: String,
    selected: Option<String>,
    equals: Option<Value>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Count {
    file: String,
    pointer: String,
    field: String,
    value: Value,
    count: usize,
}

impl Profile {
    pub fn load(selected: &Selection<'_>) -> Result<Self, String> {
        let id = selected
            .task
            .physical
            .as_ref()
            .ok_or("task has no physical profile")?;
        let path = &selected.files[id];
        let text = std::fs::read_to_string(path).map_err(|e| format!("{}: {e}", path.display()))?;
        let profile: Self =
            toml::from_str(&text).map_err(|e| format!("{}: {e}", path.display()))?;
        profile.validate(selected)?;
        Ok(profile)
    }

    fn validate(&self, selected: &Selection<'_>) -> Result<(), String> {
        if self.format != "xumi-physical-task-v1"
            || [
                &self.part,
                &self.package,
                &self.device,
                &self.primitive,
                &self.toolchain,
            ]
            .iter()
            .any(|s| s.trim().is_empty())
        {
            return Err("expected xumi-physical-task-v1 and complete target identity".into());
        }
        let task = selected.task;
        let products = task
            .steps
            .iter()
            .flat_map(Step::products)
            .collect::<BTreeSet<_>>();
        let stable = |name: &String| products.contains(name) && !task.transient.contains(name);
        if self.artifacts.values().collect::<BTreeSet<_>>().len() != self.artifacts.len() {
            return Err("two physical roles cannot claim the same product".into());
        }
        for (role, file) in &self.artifacts {
            if !ROLES.contains(&role.as_str()) || !stable(file) {
                return Err(format!(
                    "unknown role or missing stable output {role}: {file}"
                ));
            }
            if role.ends_with("_replay")
                && !task.steps.iter().any(|s| {
                    s.stdout.as_ref() == Some(file)
                        && (s.expect.is_some() || s.contains.contains_key(file))
                })
            {
                return Err(format!("{role} requires a checked stdout, got {file}"));
            }
        }
        let has = |role: &str| self.artifacts.contains_key(role);
        for role in ["synthesis", "route", "image"] {
            if !has(role) {
                return Err(format!("missing artifact {role}"));
            }
        }
        if has("timing") != self.frequency_mhz.is_some()
            || self.frequency_mhz == Some(0)
            || self.clocks == Some(0)
            || self.clocks.is_some() && !has("timing")
        {
            return Err("timing requires a positive frequency_mhz and clock count".into());
        }
        if (has("roundtrip") || has("restoration")) && !has("decode")
            || has("decoded_replay") && !has("restoration")
            || has("restoration") != self.readback.is_some()
            || self
                .readback
                .as_ref()
                .is_some_and(|r| !matches!(r.as_str(), "configuration" | "independent"))
        {
            return Err("incomplete readback chain: decode, restoration and readback mode".into());
        }
        if let Some(id) = &self.coverage {
            let references = task.references()?;
            if !selected.files.contains_key(id)
                || !has("timing")
                || ["input.model", "tool.yosys", "tool.iverilog"]
                    .iter()
                    .any(|key| !references.contains(*key))
            {
                return Err(
                    "coverage requires a package contract, timing, model, yosys and iverilog"
                        .into(),
                );
            }
        }
        for check in &self.checks {
            if !stable(&check.file)
                || !check.pointer.starts_with('/')
                || check.equals.is_some() == check.selected.is_some()
                || check
                    .selected
                    .as_ref()
                    .is_some_and(|role| !matches!(role.as_str(), "part" | "package"))
            {
                return Err(format!("invalid check on {}:{}", check.file, check.pointer));
            }
        }
        for check in &self.matches {
            if !stable(&check.file) || !check.pointer.starts_with('/') || check.field.is_empty() {
                return Err(format!(
                    "invalid inventory on {}:{}",
                    check.file, check.pointer
                ));
            }
        }
        Ok(())
    }

    pub fn check_clocks(&self, timing: &xumi::timing::TimingIr) -> Result<(), String> {
        if let Some(mhz) = self.frequency_mhz {
            let hz = num_bigint::BigInt::from(mhz) * 1_000_000_u32;
            for (name, c) in &timing.clocks {
                let expected = c.waveform.period.frequency();
                if expected.hertz() != &num_rational::BigRational::from_integer(hz.clone()) {
                    return Err(format!(
                        "E_PHYSICAL_TIMING: project clock {name} differs from {mhz} MHz"
                    ));
                }
            }
            if !timing.clocks.is_empty() && timing.clocks.len() != self.clocks.unwrap_or(1) {
                return Err("E_PHYSICAL_TIMING: project and target clock counts differ".into());
            }
        }
        Ok(())
    }

    pub fn selection(&self, name: &str) -> Value {
        json!({"task":name,"device":self.device,"primitive":self.primitive,
               "toolchain":self.toolchain,"part":self.part,"package":self.package,
               "frequency_mhz":self.frequency_mhz,"clocks":self.frequency_mhz.map(|_| self.clocks.unwrap_or(1)),
               "readback":self.readback.as_deref().unwrap_or("not_run"), "coverage":self.coverage})
    }

    /// Inspect only outputs bound to the task; serialize observations separately
    /// from claims made by the package. A passing fmax is never timing signoff.
    pub fn observe(&self, dir: &Path, steps: &[Value]) -> Result<Value, String> {
        let files = steps
            .iter()
            .flat_map(|s| s["outputs"].as_object().unwrap())
            .collect::<BTreeMap<_, _>>();
        let mut observed = json!({});
        for role in ROLES {
            let Some(file) = self.artifacts.get(role) else {
                observed[role] = json!({"status":"not_run"});
                continue;
            };
            let status = match role {
                "roundtrip" => {
                    if files[file] != files[&self.artifacts["image"]] {
                        return Err("E_PHYSICAL_BITS: repacked image differs".into());
                    }
                    "identical"
                }
                "timing" => "setup_estimate",
                "mapped_replay" | "routed_replay" | "decoded_replay" => "checked",
                _ => "produced",
            };
            observed[role] = json!({"file":file,"sha256":files[file],"status":status});
        }
        let mut documents = BTreeMap::new();
        for file in self
            .checks
            .iter()
            .map(|c| &c.file)
            .chain(self.matches.iter().map(|c| &c.file))
            .chain(self.artifacts.get("timing"))
            .chain(self.artifacts.get("restoration"))
        {
            if let std::collections::btree_map::Entry::Vacant(entry) = documents.entry(file) {
                let raw = std::fs::read_to_string(dir.join(file))
                    .map_err(|e| format!("E_OUTPUT: {file}: {e}"))?;
                let doc = xumi::strict_json(&raw).map_err(|e| format!("E_OUTPUT: {file}: {e}"))?;
                entry.insert(doc);
            }
        }
        for check in &self.checks {
            let expected = match check.selected.as_deref() {
                Some("part") => json!(self.part),
                Some("package") => json!(self.package),
                _ => check.equals.clone().expect("validated check"),
            };
            let value = documents[&check.file].pointer(&check.pointer);
            if value != Some(&expected) {
                return Err(format!(
                    "E_PHYSICAL_IDENTITY: {}:{} expected {expected}, found {value:?}",
                    check.file, check.pointer
                ));
            }
        }
        for check in &self.matches {
            let cells = documents[&check.file]
                .pointer(&check.pointer)
                .and_then(Value::as_object)
                .ok_or_else(|| {
                    format!("E_PHYSICAL_MODEL: missing {}:{}", check.file, check.pointer)
                })?;
            let count = cells
                .values()
                .filter(|c| c.get(&check.field) == Some(&check.value))
                .count();
            if count != check.count {
                return Err(format!(
                    "E_PHYSICAL_MODEL: {}:{} expected {} instances of {}, found {count}",
                    check.file, check.pointer, check.count, check.value
                ));
            }
        }
        if let Some(file) = self.artifacts.get("restoration") {
            let doc = &documents[file];
            let mode = self.readback.as_deref().unwrap();
            if doc.get("readback").is_none() && doc.get("independent_routing").is_none()
                || doc.get("readback").is_some_and(|s| s != mode)
                || doc
                    .get("independent_routing")
                    .is_some_and(|v| *v != (mode == "independent"))
            {
                return Err(
                    "E_PHYSICAL_BITS: restoration report differs from requested scope".into(),
                );
            }
            observed["restoration"]["scope"] = mode.into();
        }
        if let Some(file) = self.artifacts.get("timing") {
            let clocks = documents[file]["fmax"]
                .as_object()
                .ok_or("E_PHYSICAL_TIMING: missing fmax")?;
            if clocks.len() != self.clocks.unwrap_or(1) {
                return Err("E_PHYSICAL_TIMING: different number of reported clocks".into());
            }
            let required = f64::from(self.frequency_mhz.unwrap());
            for (name, clock) in clocks {
                if name.is_empty()
                    || clock["constraint"].as_f64() != Some(required)
                    || !clock["achieved"]
                        .as_f64()
                        .is_some_and(|n| n.is_finite() && n >= required)
                {
                    return Err(format!(
                        "E_PHYSICAL_TIMING: {name} expected {required} MHz, got {clock}"
                    ));
                }
            }
            observed["timing"]["fmax"] = json!(clocks);
        }
        Ok(observed)
    }
}
