//! Data-only programmable fabric. A wire is one electrically common conductor;
//! a directed switch may join two conductors for one logical net.
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

mod configure;
pub use configure::site_writes;
mod data;
pub use data::unique_pins;
pub mod description;
pub mod encode;
pub mod interface;
pub mod joint;
pub mod pir;
pub mod pnr;
pub mod profile;
pub mod synth;
pub mod timing;

pub type Net = usize;
pub type Wire = u32;
/// A required configuration value: address << 1 | value.
pub type Write = u32;
pub type PinMap = BTreeMap<String, String>;

// Keep rising mode keys stable in device data and saved implementations.
// The suffix denotes a sampling edge, never a phase inversion on the net.
const DFF: [&str; 2] = ["dff", "dff_falling"];
const SAMPLED: [&str; 2] = ["registered_table", "registered_table_falling"];

#[derive(Clone, Copy)]
struct ResetControl {
    asynchronous: bool,
    active_high: bool,
    value: bool,
}

fn register_kind(falling: bool, reset: Option<ResetControl>, enable: Option<bool>) -> String {
    if reset.is_none() && enable.is_none() {
        return DFF[usize::from(falling)].into();
    }
    let polarity = |high| if high { "high" } else { "low" };
    let mut kind = match reset {
        Some(ResetControl {
            asynchronous,
            active_high: high,
            value,
        }) => {
            let prefix = if asynchronous { "adff" } else { "sdff" };
            format!("{prefix}_{}_{}", polarity(high), u8::from(value))
        }
        None => "dff".to_string(),
    };
    if let Some(high) = enable {
        kind.push_str("_ce_");
        kind.push_str(polarity(high));
    }
    if falling {
        kind.push_str("_falling");
    }
    kind
}

fn discrete_register(kind: &str) -> bool {
    DFF.contains(&kind)
        || kind.starts_with("adff_")
        || kind.starts_with("sdff_")
        || kind.starts_with("dff_ce_")
}

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq, Eq)]
pub struct Circuit {
    pub cells: Vec<Cell>,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq, Eq)]
pub struct Cell {
    pub name: String,
    pub kind: String,
    pub inputs: BTreeMap<String, Net>,
    pub outputs: BTreeMap<String, Net>,
    /// Concatenated parameter bits, least significant first.
    pub params: Vec<u8>,
}

// Both programmable and fixed cuts receive temporary names before repacking.
fn anonymous_cut(kind: &str, name: &str) -> bool {
    (kind == "lut" || kind.starts_with("truth:"))
        && name
            .strip_prefix("$lut")
            .is_some_and(|suffix| !suffix.is_empty() && suffix.bytes().all(|c| c.is_ascii_digit()))
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Device {
    pub schema: u32,
    pub part: String,
    pub package: String,
    pub revision: String,
    pub switches_sha256: String,
    pub lut_inputs: usize,
    pub wires: u32,
    pub bits: u32,
    /// Default set bits, overridden by explicit writes.
    pub ones: Vec<u32>,
    pub sites: Vec<Site>,
    pub recipe: encode::Recipe,
    #[serde(default)]
    pub timing: timing::Model,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
#[serde(deny_unknown_fields)]
pub struct Site {
    pub name: String,
    pub kind: String,
    pub x: i32,
    pub y: i32,
    /// Inclusive occupancy: site modes sharing any resource cannot coexist.
    pub resources: Vec<u32>,
    #[serde(default)]
    pub pad: Option<String>,
    #[serde(deserialize_with = "unique_pins")]
    pub pins: BTreeMap<String, Wire>,
    #[serde(default)]
    pub writes: Vec<Write>,
    /// One entry per parameter bit. Each write encodes the physical value
    /// when the logical parameter is ONE. Zero complements each value.
    #[serde(default)]
    pub params: Vec<Vec<Write>>,
}

#[derive(Debug, Clone, Copy, Serialize)]
pub struct Edge {
    pub to: Wire,
    pub start: u32,
    pub count: u32,
    pub delay_ps: u32,
    pub invert: bool,
}

#[derive(Debug, Default, Serialize)]
pub struct Graph {
    pub edges: Vec<Vec<Edge>>,
    pub writes: Vec<Write>,
}

impl Graph {
    pub fn settings(&self, edge: Edge) -> &[Write] {
        &self.writes[edge.start as usize..edge.start as usize + edge.count as usize]
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Layout {
    /// Index by cell -> site index in the device.
    pub sites: Vec<usize>,
    /// (source wire, index in the source's adjacency list) per logical net.
    pub routes: BTreeMap<Net, Vec<(Wire, usize)>>,
}
