//! Run a separate release probe on a freshly delivered CLI circuit. No
//! producer uses this test binary or its wall-clock measurements.
use serde::Deserialize;
use serde_json::json;
use std::{env, error::Error, fs, path::PathBuf, time::Instant};
use xumi::fabric::{
    encode,
    pir::{Fabric, Mapping, Negotiated, Solver},
    pnr::BranchRouter,
    Circuit, Device, PinMap,
};

#[derive(Deserialize)]
struct Pins {
    #[serde(deserialize_with = "xumi::fabric::unique_pins")]
    pins: PinMap,
}

#[test]
#[ignore = "run via experiments.stage192.router with a delivered circuit and device data"]
fn delivered_route() -> Result<(), Box<dyn Error>> {
    let data = PathBuf::from(env::var("XUMI_ROUTER_DATA")?);
    let seed = env::var("XUMI_ROUTER_SEED")?.parse()?;
    let mode = env::var("XUMI_ROUTER_SOLVER")?;
    let Pins { pins } = serde_json::from_slice(&fs::read(env::var("XUMI_ROUTER_PINS")?)?)?;
    let circuit: Circuit = serde_json::from_slice(&fs::read("circuit.json")?)?;
    let (device, graph) = Device::read(
        &fs::read(data.join("device.json"))?,
        &fs::read(data.join("switches.bin"))?,
    )?;
    let solver: &dyn Solver = match mode.as_str() {
        "negotiated" => &Negotiated,
        "branch-1" => &BranchRouter { threads: 1 },
        "branch-2" => &BranchRouter { threads: 2 },
        _ => return Err("unknown measurement mode".into()),
    };
    let start = Instant::now();
    let fabric = Fabric::new(&device, &graph);
    let mapping = Mapping {
        circuit: &circuit,
        pins: &pins,
        fabric: &fabric,
    };
    let indexed = Instant::now();
    let layout = solver.propose(&mapping, seed)?;
    let done = Instant::now();

    // Recheck with the unindexed path as a separate traversal of the graph.
    let bits = device.configure(&graph, &circuit, &pins, &layout)?;
    assert_eq!(serde_json::to_vec(&layout)?, fs::read("layout.json")?);
    assert_eq!(
        encode::encode(&bits, &device.recipe)?,
        fs::read("image.bit")?
    );
    println!(
        "router_work {}",
        json!({
            "pnr_ns": done.duration_since(start).as_nanos(),
            "indexed_route_ns": done.duration_since(indexed).as_nanos()
        })
    );
    Ok(())
}
