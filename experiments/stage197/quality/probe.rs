//! Separate pass measurements for the two single-file GateMate projects.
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
    // On schema 2 the first logical cover need not route. Run the full
    // default selection from source before looking at any CLI products.
    let (circuit, map_ns, selection) = if device.schema == 2 {
        let view = pir::Synthesis {
            design: &design,
            timing: &build.timing,
        };
        let start = Instant::now();
        let chosen = view.run_indexed(&fabric, &Value::Null, &pins, seed, None, None)?;
        let selection_ns = start.elapsed().as_nanos();
        // Time candidate generation separately. The next measurements use
        // the actual winner, including one synthesized only during search.
        let start = Instant::now();
        let covers = synth::alternatives(&design, &device)?;
        let map_ns = start.elapsed().as_nanos();
        let names: Vec<_> = covers.into_iter().map(|(name, _)| name).collect();
        let record = json!({
            "mapping": chosen.mapping, "direct_covers": names, "selection_encode_ns": selection_ns
        });
        let check = (record, chosen.layout, chosen.analysis, chosen.image);
        (chosen.circuit, map_ns, Some(check))
    } else {
        let start = Instant::now();
        let circuit = synth::synthesize(&design, &device)?;
        (circuit, start.elapsed().as_nanos(), None)
    };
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
    let layout_bytes = serde_json::to_vec(checked.layout())?;
    if serde_json::to_vec(&circuit)? != fs::read(product.join("circuit.json"))?
        || layout_bytes != fs::read(product.join("layout.json"))?
        || analysis != report["timing_analysis"]
        || image != fs::read(product.join("image.bit"))?
        || image != fs::read("probe.bit")?
    {
        return Err("probe and CLI products differ".into());
    }
    let mut result = json!({"frontend_ns":frontend_ns, "device_ns":device_ns, "map_ns":map_ns,
                            "pnr_ns":pnr_ns, "configure_ns":configure_ns, "timing_ns":timing_ns,
                            "pack_write_ns":pack_write_ns});
    if let Some((record, layout, timing, encoded)) = selection {
        if report["mapping"] != record["mapping"] {
            return Err("probe and CLI mapping differ".into());
        }
        if serde_json::to_vec(&layout)? != layout_bytes || timing != analysis || encoded != image {
            return Err("winner replay differs from full selection".into());
        }
        result["selection"] = record;
    }
    println!("{result}");
    Ok(())
}
