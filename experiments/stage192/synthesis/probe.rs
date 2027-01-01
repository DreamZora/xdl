//! Standalone release probe. The CLI and probe both see the same design
//! files. No delivered circuit may participate in the timed synthesis.
use serde::Deserialize;
use serde_json::json;
use std::{collections::BTreeMap, error::Error, fs, path::Path, time::Instant};
use xumi::{
    fabric::{synth::synthesize, Device},
    project::Project,
};

#[derive(Deserialize)]
struct Input {
    top: String,
    sources: Vec<String>,
    params: BTreeMap<String, u64>,
    images: BTreeMap<String, String>,
    timing: Vec<String>,
}

fn main() -> Result<(), Box<dyn Error>> {
    let [data, controls, reference]: [String; 3] = std::env::args()
        .skip(1)
        .collect::<Vec<_>>()
        .try_into()
        .map_err(|_| "expected device, input manifest and CLI circuit")?;
    let spec: Input = serde_json::from_slice(&fs::read(controls)?)?;
    let read = |name: &str| fs::read_to_string(name).unwrap();
    let sources = spec
        .sources
        .iter()
        .map(|path| (path.clone(), read(path)))
        .collect();
    let params = spec
        .params
        .into_iter()
        .map(|(name, n)| (name, n.into()))
        .collect();
    let images = spec
        .images
        .into_iter()
        .map(|(name, path)| (name, read(&path)))
        .collect();
    let timing: Vec<_> = spec
        .timing
        .iter()
        .map(|path| (path.as_str(), read(path)))
        .collect();
    let timing: Vec<_> = timing
        .iter()
        .map(|(path, text)| (*path, text.as_str()))
        .collect();
    let start = Instant::now();
    let design = Project::default()
        .build_with_images(&sources, &spec.top, &params, &timing, &images)
        .and_then(|build| build.simulation_design())
        .map_err(|e| format!("{e:?}"))?;
    let frontend_ns = start.elapsed().as_nanos();

    let load = Instant::now();
    let data = Path::new(&data);
    let (device, _graph) = Device::read(
        &fs::read(data.join("device.json"))?,
        &fs::read(data.join("switches.bin"))?,
    )?;
    let load_ns = load.elapsed().as_nanos();

    // Keep the very first call distinct from subsequent applications of
    // the mapper to the same checked inputs. Run the full mapper each time.
    let mut calls = Vec::with_capacity(32);
    let mut expected = None;
    for _ in 0..32 {
        let start = Instant::now();
        let result = synthesize(&design, &device)?;
        calls.push(start.elapsed().as_nanos());
        let bytes = serde_json::to_vec(&result)?;
        let expected = expected.get_or_insert_with(|| fs::read(&reference).unwrap());
        if bytes != *expected {
            let at = bytes
                .iter()
                .zip(expected.iter())
                .position(|(x, y)| x != y)
                .unwrap_or(bytes.len().min(expected.len()));
            return Err(format!("CLI and mapper disagree at circuit byte {at}").into());
        }
    }
    println!(
        "{}",
        json!({"frontend_ns":frontend_ns,"load_ns":load_ns,
        "sites":device.sites.len(),"nodes":design.nodes.len(),"calls_ns":calls})
    );
    Ok(())
}
