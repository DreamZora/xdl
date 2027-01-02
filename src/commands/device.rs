//! Device authoring and the shared input boundary for native implementation.
mod diff;
mod inspect;

use super::digest;
use crate::extensions::output::{output_error, Staging};
use serde::{de::Error, Deserialize, Deserializer, Serialize};
use serde_json::{json, value::RawValue, Value};
use std::{fs, io, path::Path, process::ExitCode};
use xumi::fabric::{
    description::{self, Description},
    Device,
};

const HELP: &str = "Usage: xumi device check DIR
       xumi device compile DIR --out NEW_DIR
       xumi device inspect DIR [--image FILE] [--site NAME | --switch NAME | --wire NAME | --wire-id N | --bit N]...
       xumi device inspect --report FILE
       xumi device diff DIR BEFORE AFTER [--instance PATH]
Check a named device.toml, a compiled device.pir.json or a compact device.json
and switches.bin pair. Compile a schema 2 device.toml into a standalone package.
Use the directory directly with xumi implement --device-data DIR.
Inspect physical declarations or explain a saved native report or rejection.
With --image, check the entire binary image and read back configuration values.
Wire queries list incoming switches. A compatible encoding does not prove use.
Diff compares two complete implementation directories against the same device.
No design, board constraints or external tools are needed.";

const SOURCE: &str = "device.toml";
const PACK: &str = "device.pir.json";
const FORMAT: &str = "xumi.device";
const VERSION: u32 = 1;

// Both pin requests and saved reports carry a set, never selector bit values.
pub(super) fn disabled_switches<'de, D: Deserializer<'de>>(
    input: D,
) -> Result<Vec<String>, D::Error> {
    let mut names = Vec::<String>::deserialize(input)
        .map_err(|e| D::Error::custom(format!("disabled_switches: {e}")))?;
    names.sort_unstable();
    if let Some(pair) = names.windows(2).find(|pair| pair[0] == pair[1]) {
        return Err(D::Error::custom(format!(
            "disabled_switches: duplicate switch {:?}",
            pair[0]
        )));
    }
    Ok(names)
}

// Serialize from the checked graph. On input, borrow the three derived sections
// as opaque bytes: no index, range or binding from a package is ever followed.
#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Package<D, G, B> {
    format: String,
    version: u32,
    source: String,
    source_sha256: String,
    device: D,
    graph: G,
    bindings: B,
}

fn verify(section: &str, raw: &RawValue, value: &impl Serialize) -> Result<(), String> {
    let expected = serde_json::to_vec(value).map_err(|e| e.to_string())?;
    if raw.get().as_bytes() != expected {
        return Err(format!(
            "{section}: canonical data differs from compiled {SOURCE}; recompile the package"
        ));
    }
    Ok(())
}

fn replay(bytes: &[u8]) -> Result<(Description, String), String> {
    let package: Package<&RawValue, &RawValue, &RawValue> =
        serde_json::from_slice(bytes).map_err(|e| e.to_string())?;
    if package.format != FORMAT || package.version != VERSION {
        return Err(format!(
            "expected format {FORMAT} version {VERSION}, got {} version {}",
            package.format, package.version
        ));
    }
    let id = digest(&package.source);
    if package.source_sha256 != id {
        return Err(format!("source_sha256: integrity mismatch with {SOURCE}"));
    }
    let desc = description::compile(&package.source)?;
    verify("device", package.device, &desc.device)?;
    verify("graph", package.graph, &desc.graph)?;
    verify("bindings", package.bindings, &desc.bindings)?;
    Ok((desc, id))
}

enum Input {
    Legacy,
    Source,
    Compiled,
}

fn input(dir: &Path) -> Result<Input, String> {
    let present = |name| {
        let path = dir.join(name);
        match path.symlink_metadata() {
            Ok(_) => Ok(true),
            Err(e) if e.kind() == io::ErrorKind::NotFound => Ok(false),
            Err(e) => Err(format!("{}: {e}", path.display())),
        }
    };
    match (
        present(SOURCE)?,
        present(PACK)?,
        present("device.json")? || present("switches.bin")?,
    ) {
        (true, false, false) => Ok(Input::Source),
        (false, true, false) => Ok(Input::Compiled),
        (false, false, true) => Ok(Input::Legacy),
        (false, false, false) => Err(format!(
            "{}: expected {SOURCE}, {PACK} or device.json and switches.bin",
            dir.display()
        )),
        _ => Err(format!("{}: mixed device formats", dir.display())),
    }
}

fn read(dir: &Path, name: &str) -> Result<Vec<u8>, String> {
    let path = dir.join(name);
    fs::read(&path).map_err(|e| format!("{}: {e}", path.display()))
}

fn source(dir: &Path) -> Result<(Description, String, String), String> {
    let text = String::from_utf8(read(dir, SOURCE)?).map_err(|e| format!("{SOURCE}: {e}"))?;
    let desc = description::compile(&text)?;
    Ok((desc, digest(&text), text))
}

fn compact<T>(
    dir: &Path,
    decode: impl FnOnce(Vec<u8>, &Path) -> Result<(Device, T, String), String>,
) -> Result<(Device, T, Value, String), String> {
    let metadata = read(dir, "device.json")?;
    let switches = dir.join("switches.bin");
    let (device, result, id) = decode(metadata, &switches)?;
    let data = json!({"device.json":id, "switches.bin":device.switches_sha256});
    Ok((device, result, data, id))
}

/// Project locks cover the original metadata, including all inline switches.
/// A legacy device.json instead binds the bytes of its separate switches.bin.
pub(super) fn load(dir: &Path) -> Result<(Description, Value, String), String> {
    load_input(dir, input(dir)?)
}

fn load_input(dir: &Path, kind: Input) -> Result<(Description, Value, String), String> {
    match kind {
        Input::Legacy => {
            let (device, graph, data, id) = compact(dir, Device::read_package_file)?;
            let desc = Description {
                device,
                graph,
                bindings: Value::Null,
            };
            Ok((desc, data, id))
        }
        Input::Source => {
            let (desc, id, _) = source(dir)?;
            Ok((desc, json!({(SOURCE): id}), id))
        }
        Input::Compiled => {
            let bytes = read(dir, PACK)?;
            let (desc, id) = replay(&bytes).map_err(|e| format!("{PACK}: {e}"))?;
            Ok((desc, json!({(SOURCE): id, (PACK): digest(&bytes)}), id))
        }
    }
}

fn check(dir: &Path) -> Result<Value, String> {
    let kind = input(dir)?;
    if matches!(kind, Input::Legacy) {
        let (device, count, data, id) = compact(dir, Device::check_package_file)?;
        return Ok(summary(&device, count, data, id));
    }
    let (desc, data, id) = load_input(dir, kind)?;
    Ok(receipt(&desc, data, id))
}

fn receipt(desc: &Description, data: Value, id: String) -> Value {
    let count = desc.graph.edges.iter().map(Vec::len).sum();
    summary(&desc.device, count, data, id)
}

fn summary(device: &Device, switches: usize, data: Value, id: String) -> Value {
    json!({
        "status":"ok", "schema":device.schema, "part":device.part,
        "package":device.package, "revision":device.revision,
        "wires":device.wires, "bits":device.bits, "sites":device.sites.len(),
        "switches":switches,
        "data_sha256":data, "fabric_sha256":id,
    })
}

fn compile(dir: &Path, out: &Path) -> Result<Value, String> {
    if out.file_name().is_none() {
        return Err("E_OUTPUT: expected a new named directory".into());
    }
    let data_error = |e| format!("E_DEVICE_DATA: {e}");
    if !matches!(input(dir).map_err(data_error)?, Input::Source) {
        return Err(format!(
            "E_DEVICE_DATA: compile requires a schema 2 {SOURCE}"
        ));
    }
    let (desc, id, source) = source(dir).map_err(data_error)?;
    let package = Package {
        format: FORMAT.into(),
        version: VERSION,
        source,
        source_sha256: id.clone(),
        device: &desc.device,
        graph: &desc.graph,
        bindings: &desc.bindings,
    };
    let bytes = serde_json::to_vec(&package).map_err(|e| format!("E_OUTPUT: {e}"))?;
    let stage = Staging::new(out)?;
    fs::write(stage.products.join(PACK), &bytes).map_err(output_error)?;
    stage.publish()?;
    Ok(receipt(
        &desc,
        json!({(SOURCE):id, (PACK):digest(&bytes)}),
        id,
    ))
}

pub(super) fn run(args: impl Iterator<Item = String>) -> Result<ExitCode, String> {
    let args: Vec<_> = args.collect();
    let result = match args.as_slice() {
        [flag] if matches!(flag.as_str(), "--help" | "-h") => {
            println!("{HELP}");
            return Ok(ExitCode::SUCCESS);
        }
        [op, tail @ ..] if op == "inspect" => inspect::run(tail)?,
        [op, tail @ ..] if op == "diff" => {
            diff::run(tail).map_err(|e| format!("E_DEVICE_DIFF: {e}"))?
        }
        [op, dir] if op == "check" => {
            check(Path::new(dir)).map_err(|e| format!("E_DEVICE_DATA: {e}"))?
        }
        [op, dir, option, out] if op == "compile" && option == "--out" => {
            compile(Path::new(dir), Path::new(out))?
        }
        _ => return Err(format!("E_DEVICE: invalid arguments\n{HELP}")),
    };
    println!("{result}");
    Ok(ExitCode::SUCCESS)
}
