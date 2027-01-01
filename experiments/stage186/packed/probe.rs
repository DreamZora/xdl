//! Time the actual PIR path separately from the production CLI and the
//! original byte-per-bit API. Every invocation starts with its own CLI files.
use serde::Deserialize;
use serde_json::json;
use std::error::Error;
use std::fs;
use std::io::Write;
use std::path::Path;
use std::time::Instant;
use xumi::fabric::{encode, pir, Circuit, Device, PinMap};

#[derive(Deserialize)]
struct Pins {
    #[serde(deserialize_with = "xumi::fabric::unique_pins")]
    pins: PinMap,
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
    let (device, graph, _) = Device::read_package(
        fs::read(data.join("device.json"))?,
        &fs::read(data.join("switches.bin"))?,
    )?;
    if device.schema != 1 {
        return Err("expected an original schema 1 device".into());
    }
    let fabric = pir::Fabric::new(&device, &graph);
    let physical = pir::Mapping {
        circuit: &circuit,
        pins: &pins,
        fabric: &fabric,
    }
    .solve(&pir::Negotiated, seed)?;

    let start = Instant::now();
    let checked = physical.verify()?;
    let pack = Instant::now();
    let image = checked.encode()?;
    let encoded = Instant::now();
    fs::File::create_new("probe.bit")?.write_all(&image)?;
    let closed = Instant::now();

    // Recheck after the measured interval, first against the actual delivery
    // and then against the public full outgoing scan and byte encoder.
    if serde_json::to_vec(checked.layout())? != fs::read("layout.json")? {
        return Err("layout differs from CLI".into());
    }
    if image != fs::read("image.bit")? || image != fs::read("probe.bit")? {
        return Err("image differs from CLI or file on disk".into());
    }
    let bits = device.configure(&graph, &circuit, &pins, checked.layout())?;
    if bits.len() != device.bits as usize || encode::encode(&bits, &device.recipe)? != image {
        return Err("byte-per-bit control differs from PIR".into());
    }
    println!(
        "{}",
        json!({
            "configure_ns": pack.duration_since(start).as_nanos(),
            "encode_ns": encoded.duration_since(pack).as_nanos(),
            "pack_write_ns": closed.duration_since(pack).as_nanos(),
            "configure_write_ns": closed.duration_since(start).as_nanos(),
            "configuration_bits": bits.len(),
            "byte_replay": "matched",
        })
    );
    Ok(())
}
