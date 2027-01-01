//! Separate pass measurements for the two single-file schema-1 projects.
//! Run only after CLI delivery. No probe data is fed into either implementation.
use serde_json::{json, Value};
use std::collections::BTreeMap;
use std::error::Error;
use std::fs;
use std::io::Write;
use std::path::Path;
use std::time::Instant;
use xumi::fabric::{pir, synth, timing, Device, PinMap};
use xumi::project::Project;

fn main() -> Result<(), Box<dyn Error>> {
    let [source, name, data, seed, product]: [String; 5] = std::env::args()
        .skip(1)
        .collect::<Vec<_>>()
        .try_into()
        .map_err(|_| "expected input directory, design, data, seed and delivery")?;
    let (source, data, product) = (Path::new(&source), Path::new(&data), Path::new(&product));
    let seed = seed.parse::<u64>()?;
    let pin_file: Value = serde_json::from_slice(&fs::read(source.join("pins.json"))?)?;
    let pins: PinMap = serde_json::from_value(pin_file["pins"].clone())?;

    let start = Instant::now();
    let top = format!("{name}.xum");
    let constraint = format!("{name}.xumt");
    let files = BTreeMap::from([(top.clone(), fs::read_to_string(source.join(&top))?)]);
    let constraints = fs::read_to_string(source.join(&constraint))?;
    let mut images = BTreeMap::new();
    if name == "masked_bank" {
        images.insert("DATA".into(), fs::read_to_string(source.join("table.hex"))?);
    }
    let build = Project::default()
        .build_with_images(
            &files,
            &top,
            &Default::default(),
            &[(&constraint, &constraints)],
            &images,
        )
        .map_err(|e| e.message)?;
    let design = build.simulation_design().map_err(|e| e.message)?;
    let frontend_ns = start.elapsed().as_nanos();
    let start = Instant::now();
    let (device, graph) = Device::read(
        &fs::read(data.join("device.json"))?,
        &fs::read(data.join("switches.bin"))?,
    )?;
    let fabric = pir::Fabric::new(&device, &graph);
    let device_ns = start.elapsed().as_nanos();
    let start = Instant::now();
    let circuit = synth::synthesize(&design, &device)?;
    let map_ns = start.elapsed().as_nanos();
    let start = Instant::now();
    let mapping = pir::Mapping {
        circuit: &circuit,
        pins: &pins,
        fabric: &fabric,
    };
    let layout = mapping.solve(&pir::Negotiated, seed)?;
    let pnr_ns = start.elapsed().as_nanos();
    let start = Instant::now();
    let checked = layout.verify()?;
    let configure_ns = start.elapsed().as_nanos();
    let start = Instant::now();
    let analysis = timing::analyze(&device, &graph, &circuit, checked.layout(), &build.timing)?;
    let timing_ns = start.elapsed().as_nanos();
    let start = Instant::now();
    let image = checked.encode()?;
    fs::File::create_new("probe.bit")?.write_all(&image)?;
    let pack_write_ns = start.elapsed().as_nanos();

    let report: Value = serde_json::from_slice(&fs::read(product.join("report.json"))?)?;
    if serde_json::to_vec(&circuit)? != fs::read(product.join("circuit.json"))?
        || serde_json::to_vec(checked.layout())? != fs::read(product.join("layout.json"))?
        || analysis != report["timing_analysis"]
        || image != fs::read(product.join("image.bit"))?
        || image != fs::read("probe.bit")?
    {
        return Err("probe and CLI products differ".into());
    }
    println!(
        "{}",
        json!({"frontend_ns":frontend_ns, "device_ns":device_ns, "map_ns":map_ns,
               "pnr_ns":pnr_ns, "configure_ns":configure_ns, "timing_ns":timing_ns,
               "pack_write_ns":pack_write_ns})
    );
    Ok(())
}
