//! Separate probe; the actual CLI is built without instrumentation.
//! Run in the directory containing the delivered circuit, layout and image.
use serde::Deserialize;
use serde_json::json;
use std::error::Error;
use std::fs;
use std::io::Write;
use std::path::Path;
use std::time::Instant;
use xumi::fabric::{encode::encode, pnr, Circuit, Device, Graph, Layout, PinMap};

#[derive(Deserialize)]
struct Pins {
    #[serde(deserialize_with = "xumi::fabric::unique_pins")]
    pins: PinMap,
}

// Count the two traversal domains independently, after all timed passes.
// Every driven root and every reached destination has an owner, including
// outputs without loads. A switch may be eligible without being selected.
fn domains(device: &Device, graph: &Graph, circuit: &Circuit, layout: &Layout) -> (usize, usize) {
    let mut owned = vec![false; graph.edges.len()];
    for (cell, &site) in circuit.cells.iter().zip(&layout.sites) {
        for pin in cell.outputs.keys() {
            owned[device.sites[site].pins[pin] as usize] = true;
        }
    }
    for &(from, index) in layout.routes.values().flatten() {
        owned[graph.edges[from as usize][index].to as usize] = true;
    }
    let edges = graph.edges.iter().map(Vec::len).sum();
    let inbound = graph
        .edges
        .iter()
        .flatten()
        .filter(|edge| owned[edge.to as usize])
        .count();
    (edges, inbound)
}

fn main() -> Result<(), Box<dyn Error>> {
    let [data, constraints, seed]: [String; 3] = std::env::args()
        .skip(1)
        .collect::<Vec<_>>()
        .try_into()
        .map_err(|_| "expected device directory, pin file and seed")?;
    let data = Path::new(&data);
    let seed = seed.parse::<u64>()?;
    let Pins { pins } = serde_json::from_slice(&fs::read(constraints)?)?;
    let circuit: Circuit = serde_json::from_slice(&fs::read("circuit.json")?)?;

    let read = Instant::now();
    let metadata = fs::read(data.join("device.json"))?;
    let switches = fs::read(data.join("switches.bin"))?;
    let read_ns = read.elapsed().as_nanos();
    let build = Instant::now();
    let (device, graph) = Device::read(&metadata, &switches)?;
    let graph_ns = build.elapsed().as_nanos();
    drop((metadata, switches));

    // The old public entry point builds its private index during routing.
    // Compare the combined span, never a search stripped of its index.
    let pnr = Instant::now();
    #[cfg(indexed)]
    let incoming = pnr::Incoming::new(&graph);
    let index_ns = cfg!(indexed).then(|| pnr.elapsed().as_nanos());
    let route = Instant::now();
    #[cfg(indexed)]
    let layout = pnr::place_route_indexed(&circuit, &device, &graph, &pins, seed, &incoming)?;
    #[cfg(not(indexed))]
    let layout = pnr::place_route(&circuit, &device, &graph, &pins, seed)?;
    let indexed_route_ns = cfg!(indexed).then(|| route.elapsed().as_nanos());
    let pnr_ns = pnr.elapsed().as_nanos();

    let copy = format!(".probe-{}.bit", std::process::id());
    let check = Instant::now();
    #[cfg(indexed)]
    let bits = device.configure_indexed(&graph, &circuit, &pins, &layout, &incoming)?;
    #[cfg(not(indexed))]
    let bits = device.configure(&graph, &circuit, &pins, &layout)?;
    let configure_ns = check.elapsed().as_nanos();
    let pack = Instant::now();
    let image = encode(&bits, &device.recipe)?;
    let encode_ns = pack.elapsed().as_nanos();
    // Each trial has its own directory. Match the CLI's write/close boundary,
    // leaving the CLI products intact for the independent byte comparison.
    fs::File::create_new(&copy)?.write_all(&image)?;
    let closed = Instant::now();
    let pack_write_ns = closed.duration_since(pack).as_nanos();
    let configure_write_ns = closed.duration_since(check).as_nanos();

    if serde_json::to_vec(&layout)? != fs::read("layout.json")? {
        return Err("layout differs from CLI".into());
    }
    if image != fs::read(&copy)? || image != fs::read("image.bit")? {
        return Err("image differs from CLI".into());
    }
    fs::remove_file(&copy)?;
    let (edges, inbound) = domains(&device, &graph, &circuit, &layout);
    println!(
        "{}",
        json!({
            "read_ns": read_ns, "graph_ns": graph_ns,
            "index_ns": index_ns, "indexed_route_ns": indexed_route_ns, "pnr_ns": pnr_ns,
            "configure_ns": configure_ns, "encode_ns": encode_ns,
            "pack_write_ns": pack_write_ns, "configure_write_ns": configure_write_ns,
            "edges": edges, "inbound": inbound,
        })
    );
    Ok(())
}
