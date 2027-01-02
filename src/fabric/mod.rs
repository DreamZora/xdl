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

fn register_kind(falling: bool, asynchronous: Option<(bool, bool)>) -> String {
    let Some((high, value)) = asynchronous else {
        return DFF[usize::from(falling)].into();
    };
    let polarity = if high { "high" } else { "low" };
    let edge = if falling { "_falling" } else { "" };
    format!("adff_{polarity}_{}{edge}", u8::from(value))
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
