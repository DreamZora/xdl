use super::Fields;
use serde::Deserialize;
use std::collections::BTreeSet;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Contract {
    pub format: String,
    pub top: String,
    pub cells: Fields<usize>,
    pub model: Model,
    pub timing: Timing,
    pub joint: Option<Joint>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Model {
    pub sources: Vec<String>,
    pub defines: Vec<String>,
    pub files: Fields<String>,
}

#[derive(Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Timing {
    pub settings: Fields<String>,
    pub clock: String,
    pub edge: String,
    pub frequency_hz: u64,
    pub port: String,
    pub width: usize,
    pub through: Vec<Step>,
    pub capture: Capture,
}

#[derive(Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Step {
    pub r#type: String,
    pub output: String,
    pub input: String,
}

#[derive(Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Capture {
    pub r#type: String,
    pub output: String,
    pub clock: String,
    pub data: Vec<String>,
    pub parameters: Fields<String>,
}

fn ident(name: &str) -> bool {
    name.starts_with(|c: char| c.is_ascii_alphabetic() || c == '_')
        && name.bytes().all(|c| c.is_ascii_alphanumeric() || c == b'_')
}

fn names(items: &[String]) -> bool {
    let mut seen = BTreeSet::new();
    items
        .iter()
        .all(|name| !name.is_empty() && seen.insert(name))
}

impl Contract {
    pub fn parse(input: &[u8]) -> Result<Self, String> {
        let text = std::str::from_utf8(input).map_err(|e| e.to_string())?;
        let plan: Self = toml::from_str(text).map_err(|e| e.to_string())?;
        if !matches!(
            (plan.format.as_str(), &plan.joint),
            ("xumi-coverage-v1", None) | ("xumi-coverage-v2", Some(_))
        ) {
            return Err(format!("unsupported contract version {}", plan.format));
        }
        if !ident(&plan.top) {
            return Err("unsupported top name".into());
        }
        if plan.cells.is_empty()
            || plan
                .cells
                .iter()
                .any(|(name, n)| name.is_empty() || *n == 0)
        {
            return Err("expected positive mapped cell counts".into());
        }
        let model = &plan.model;
        if !names(&model.sources)
            || model.sources.is_empty()
            || model
                .sources
                .iter()
                .any(|path| !model.files.contains_key(path))
        {
            return Err("unbound or duplicate model sources".into());
        }
        if !names(&model.defines) || !model.defines.iter().all(|name| ident(name)) {
            return Err("invalid preprocessor switch".into());
        }
        for (name, digest) in &model.files {
            if !name.starts_with(|c: char| c.is_ascii_alphanumeric() || c == '_')
                || !name
                    .bytes()
                    .all(|b| b.is_ascii_alphanumeric() || b"_.-".contains(&b))
                || digest.len() != 64
                || !digest
                    .bytes()
                    .all(|b| b.is_ascii_hexdigit() && !b.is_ascii_uppercase())
            {
                return Err(format!("invalid model file or SHA-256: {name}"));
            }
        }
        let t = &plan.timing;
        if !matches!(t.edge.as_str(), "posedge" | "negedge")
            || t.clock.is_empty()
            || t.port.is_empty()
            || t.frequency_hz == 0
            || t.width == 0
        {
            return Err("expected clock event, output, positive frequency and width".into());
        }
        if t.through
            .iter()
            .any(|s| s.r#type.is_empty() || s.output.is_empty() || s.input.is_empty())
        {
            return Err("invalid output path".into());
        }
        let c = &t.capture;
        if c.r#type.is_empty()
            || c.output.is_empty()
            || c.clock.is_empty()
            || c.data.is_empty()
            || !names(&c.data)
        {
            return Err("invalid capture register or data pins".into());
        }
        if t.settings.is_empty()
            || t.settings
                .iter()
                .chain(&c.parameters)
                .any(|(key, value)| key.is_empty() || value.is_empty())
        {
            return Err("invalid settings or capture parameters".into());
        }
        if let Some(joint) = &plan.joint {
            joint.validate(t)?;
        }
        Ok(plan)
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Joint {
    pub task: String,
    pub contract: String,
    pub netlist: String,
    pub mapping: String,
    pub source: String,
    pub routed: String,
    pub report: String,
    pub sdf: String,
    pub origin: crate::commands::physical::source::Layout,
    pub secondary: Secondary,
    pub crossings: Vec<Crossing>,
    pub blocks: Vec<Block>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Secondary {
    pub clock: String,
    pub port: String,
    pub width: usize,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Crossing {
    pub signal: String,
    pub input: String,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Block {
    pub operation: String,
    pub r#type: String,
    pub suffix: String,
    pub output: String,
    pub width: usize,
    pub clocks: Vec<String>,
    pub first: Fields<usize>,
    pub parameters: Fields<String>,
    #[serde(default)]
    pub pins: Vec<PinGroup>,
    #[serde(default)]
    pub inputs: Vec<InputBus>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct PinGroup {
    pub clock: String,
    pub ports: Vec<String>,
    #[serde(default)]
    pub external: bool,
}

impl Joint {
    pub fn validate(&self, primary: &Timing) -> Result<(), String> {
        let s = &self.secondary;
        if s.clock.is_empty()
            || s.clock == primary.clock
            || s.port.is_empty()
            || s.port == primary.port
            || s.width == 0
        {
            return Err("expected another clock and registered output".into());
        }
        let mut signals = BTreeSet::new();
        if self.crossings.is_empty()
            || self.crossings.iter().any(|c| {
                !signals.insert(&c.signal)
                    || !ident(&c.signal)
                    || !primary.capture.data.contains(&c.input)
            })
        {
            return Err("expected distinct synchronizers with capture inputs".into());
        }
        let mut ops = BTreeSet::new();
        if self.blocks.is_empty() {
            return Err("no hard blocks selected".into());
        }
        for b in &self.blocks {
            let mut pins = BTreeSet::new();
            if b.operation.is_empty()
                || !ops.insert(&b.operation)
                || b.r#type.is_empty()
                || !names(&b.clocks)
                || b.output.is_empty()
                || b.width == 0
                || b.first.is_empty()
                || b.first
                    .iter()
                    .any(|(name, first)| name.is_empty() || *first >= b.width)
                || b.pins.iter().any(|g| {
                    !b.clocks.contains(&g.clock)
                        || g.ports.is_empty()
                        || g.ports.iter().any(|s| s.is_empty() || !pins.insert(s))
                })
            {
                return Err(format!(
                    "invalid or repeated hard block contract: {}",
                    b.operation
                ));
            }
        }
        Ok(())
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct InputBus {
    pub bus: String,
    pub prefix: String,
    pub net: String,
    pub low: usize,
    pub count: usize,
}
