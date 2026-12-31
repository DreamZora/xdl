//! A package supplies the cell, pin and parameter names. Compile both ends
//! once per request, and check the generated views before accepting raw logs.
mod events;
mod views;

use crate::extensions::output::Staging;
use crate::Files;
use num_bigint::BigInt;
use num_traits::{ToPrimitive, Zero};
use serde::Deserialize;
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};
use std::fs;
use std::path::Path;
use std::process::ExitCode;
use xumi::project::Project;

type Result<T> = std::result::Result<T, String>;
const HELP: &str = "Usage: xumi clock_model PROJECT --primitive SPEC (--out NEW_DIR | --verify DIR)
Prepare two Xumi designs, a multiplying clock model harness and an OpenSTA pin view.
--verify checks those files, events.log, clocks.log and actual.sdc against the inputs.
Use the extension task to run the external simulator and STA in between.";
const PS_PER_SECOND: u64 = 1_000_000_000_000;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Primitive {
    device: String,
    cell: String,
    source_pin: String,
    output_pin: String,
    lock_pin: String,
    period_parameter: String,
    multiply_parameter: String,
    relation: String,
    multiply_max: u32,
    phase_deg: i32,
    clock_owner: String,
    lock_edges: u32,
    timeout_ps: u32,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Design {
    schema: u8,
    device: String,
    source: Unit,
    sink: Unit,
    derived: Vec<Clock>,
    simulation: Stimulus,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Unit {
    file: String,
    libs: Vec<String>,
    clock: String,
    inputs: BTreeMap<String, Value>,
    probe: Option<String>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Clock {
    instance: String,
    relation: String,
    input_hz: u64,
    output_hz: u64,
    multiply: u32,
    phase_deg: i32,
    clock_owner: String,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Stimulus {
    reference_edges: Vec<u32>,
    gap_cycles: u32,
    samples: Vec<String>,
}

struct Endpoint {
    name: String,
    clock: String,
    period: u64,
    pins: BTreeMap<String, String>,
    connections: Vec<String>,
    timing: Value,
    signature: Value,
    rtl: String,
    files: BTreeMap<String, String>,
}

fn identifier(name: &str) -> Result<()> {
    if name.is_empty()
        || name
            .bytes()
            .enumerate()
            .any(|(i, c)| c != b'_' && !c.is_ascii_alphabetic() && !(i > 0 && c.is_ascii_digit()))
    {
        return Err(format!("E_IDENTIFIER: {name:?}"));
    }
    Ok(())
}

impl Unit {
    fn compile(&self, wire: &str) -> Result<Endpoint> {
        let files = Files {
            top: self.file.clone(),
            libs: self.libs.clone(),
            libraries: BTreeMap::new(),
            library_roots: vec![],
            extensions: None,
            output: None,
            timing: BTreeSet::new(),
            images: BTreeMap::new(),
        };
        let (build, _) = files.build(
            &mut Project::default(),
            &BTreeMap::new(),
            std::iter::empty(),
        )?;
        let timing = build.timing_json();
        let signature = build.signature();
        let clock = &self.clock;
        if build.timing.clocks.len() != 1 || timing["unconstrained_clocks"] != json!([]) {
            return Err(format!(
                "E_CLOCK_COUNT: {} requires one constrained clock",
                files.top
            ));
        }
        let binding = build
            .timing
            .clocks
            .get(clock)
            .ok_or_else(|| format!("E_CLOCK_SOURCE: {}.{clock}", files.top))?;
        let waveform = &binding.waveform;
        let ps = waveform.period.seconds() * BigInt::from(PS_PER_SECOND);
        if !ps.is_integer()
            || !waveform.rise.is_zero()
            || waveform.fall.clone() * BigInt::from(2) != *waveform.period.seconds()
        {
            return Err(format!(
                "E_WAVEFORM: {clock} requires whole ps, rising at 0 and 50% duty"
            ));
        }
        // Both edges must be exact in OpenSTA's two-decimal ns table.
        let period = ps
            .to_integer()
            .to_u64()
            .filter(|n| *n < i32::MAX as u64 && n % 20 == 0)
            .ok_or_else(|| format!("E_PRECISION: {ps} ps"))?;
        identifier(&build.top)?;
        let inputs = signature["inputs"].as_object().unwrap();
        let outputs = signature["outputs"].as_object().unwrap();
        let mut pins = BTreeMap::new();
        let mut connections = vec![format!(".{clock}({wire})")];
        if inputs.len() != self.inputs.len() + 1 {
            return Err(format!(
                "E_INPUTS: bind every nonclock input of {}",
                build.top
            ));
        }
        for (direction, ports) in [("input", inputs), ("output", outputs)] {
            for (pin, ty) in ports {
                identifier(pin)?;
                if ty["width"] != 1 {
                    return Err(format!("E_INTERFACE: {}.{pin} is not scalar", build.top));
                }
                pins.insert(pin.clone(), direction.to_owned());
                if direction == "input" && pin != clock {
                    let net = match self.inputs.get(pin) {
                        Some(v) if v == "reset" => "rst",
                        Some(v) if v == 0 => "1'b0",
                        Some(v) if v == 1 => "1'b1",
                        _ => {
                            return Err(format!(
                                "E_INPUTS: {}.{pin} requires 0, 1 or reset",
                                build.top
                            ))
                        }
                    };
                    connections.push(format!(".{pin}({net})"));
                }
            }
        }
        if let Some(probe) = &self.probe {
            let domain = outputs
                .get(probe)
                .and_then(|p| p["domain"].as_str())
                .ok_or_else(|| format!("E_PROBE: {}.{probe}", build.top))?;
            let attr = &signature["domains"][domain];
            if attr["clock"] != *clock || attr["edge"] != "rising" {
                return Err(format!(
                    "E_PROBE_DOMAIN: {}.{probe} requires rising({clock})",
                    build.top
                ));
            }
            connections.push(format!(".{probe}(q)"));
        }
        let rtl = build
            .rtl("v", true, false)
            .map_err(|e| files.diagnostic(e))?;
        // Imported files belong to the project, not the package lock. Bind
        // their exact contents too, including edits that leave the RTL alone.
        let sources = build
            .source_files()
            .map(|(path, text)| (path.to_owned(), crate::extensions::hash(text)))
            .collect();
        Ok(Endpoint {
            name: build.top,
            clock: clock.clone(),
            period,
            pins,
            connections,
            timing,
            signature,
            rtl,
            files: sources,
        })
    }
}

struct Model<'a> {
    spec: &'a Primitive,
    clock: &'a Clock,
    stimulus: &'a Stimulus,
    source: Endpoint,
    sink: Endpoint,
}

impl<'a> Model<'a> {
    fn bind(design: &'a Design, spec: &'a Primitive) -> Result<Self> {
        if design.schema != 1 || design.device != spec.device {
            return Err(format!("E_DEVICE: expected schema 1 and {}", spec.device));
        }
        let [clock] = design.derived.as_slice() else {
            return Err("E_CLOCK_COUNT: expected one derived clock".into());
        };
        if clock.clock_owner != spec.clock_owner || spec.clock_owner != "adapter" {
            return Err("E_CLOCK_OWNER: conflicting owners".into());
        }
        if clock.relation != "multiply"
            || clock.relation != spec.relation
            || clock.phase_deg != 0
            || spec.phase_deg != 0
        {
            return Err("E_RELATION: expected a zero-phase integer multiplier".into());
        }
        if clock.input_hz == 0
            || clock.output_hz == 0
            || clock.multiply == 0
            || clock.multiply > spec.multiply_max
            || spec.lock_edges == 0
        {
            return Err(format!(
                "E_PARAMETER: positive frequencies and multiplier in 1..={}",
                spec.multiply_max
            ));
        }
        if design.source.probe.is_some() || design.sink.probe.is_none() {
            return Err("E_PROBE: only the receiving endpoint requires a probe".into());
        }
        for id in [
            &clock.instance,
            &spec.cell,
            &spec.source_pin,
            &spec.output_pin,
            &spec.lock_pin,
            &spec.period_parameter,
            &spec.multiply_parameter,
        ] {
            identifier(id)?;
        }
        let source = design.source.compile(&design.source.clock)?;
        let sink = design.sink.compile("fast")?;
        for names in [
            vec![
                &*source.name,
                &*sink.name,
                &*spec.cell,
                "ClockHarness",
                "ClockTest",
            ],
            vec![
                &*source.clock,
                &*clock.instance,
                "original",
                "sink",
                "fast",
                "locked",
                "rst",
                "q",
            ],
            vec![
                &*spec.source_pin,
                &*spec.output_pin,
                &*spec.lock_pin,
                &*spec.period_parameter,
                &*spec.multiply_parameter,
            ],
        ] {
            if names.iter().collect::<BTreeSet<_>>().len() != names.len() {
                return Err(format!("E_INSTANCE: colliding identifiers: {names:?}"));
            }
        }
        if clock.input_hz.checked_mul(source.period) != Some(PS_PER_SECOND) {
            return Err(format!(
                "E_INPUT_CLOCK: {} ps does not match {} Hz",
                source.period, clock.input_hz
            ));
        }
        if clock.output_hz.checked_mul(sink.period) != Some(PS_PER_SECOND)
            || sink.period * u64::from(clock.multiply) != source.period
        {
            return Err(format!(
                "E_RATE: {} ps x{} does not produce {} ps",
                source.period, clock.multiply, sink.period
            ));
        }
        let model = Model {
            spec,
            clock,
            source,
            sink,
            stimulus: &design.simulation,
        };
        model.check_stimulus()?;
        Ok(model)
    }
}

fn read(path: &Path) -> Result<String> {
    fs::read_to_string(path).map_err(|e| format!("{}: {e}", path.display()))
}

fn parse<T: serde::de::DeserializeOwned>(path: &Path) -> Result<T> {
    toml::from_str(&read(path)?).map_err(|e| format!("{}: E_CLOCK_CONFIG: {e}", path.display()))
}

pub(crate) fn run(mut args: impl Iterator<Item = String>) -> Result<ExitCode> {
    let project = args.next().ok_or(HELP)?;
    if matches!(project.as_str(), "-h" | "--help") {
        println!("{HELP}");
        return Ok(ExitCode::SUCCESS);
    }
    let mut primitive = None;
    let mut action = None;
    while let Some(flag) = args.next() {
        match flag.as_str() {
            "--primitive" if primitive.is_none() => primitive = Some(args.next().ok_or(HELP)?),
            "--out" | "--verify" if action.is_none() => {
                action = Some((flag == "--verify", args.next().ok_or(HELP)?))
            }
            _ => return Err(HELP.into()),
        }
    }
    let (verify, dir) = action.ok_or(HELP)?;
    let dir = std::path::absolute(dir).map_err(|e| format!("E_IO: {e}"))?;
    let project = Path::new(&project);
    let config = parse(project)?;
    let spec = parse(Path::new(&primitive.ok_or(HELP)?))?;
    // The RTL emitter relativizes source comments to the current directory.
    // Use the project as the single CLI base for preparation and later checks.
    std::env::set_current_dir(crate::containing_dir(project)).map_err(|e| format!("E_IO: {e}"))?;
    let model = Model::bind(&config, &spec)?;
    let assets = model.assets();
    if verify {
        for (name, content) in assets {
            if read(&dir.join(name))? != content {
                return Err(format!(
                    "E_STALE_MODEL: {name} no longer matches the design"
                ));
            }
        }
        let events = model.verify_events(&read(&dir.join("events.log"))?)?;
        let clocks = model.verify_clocks(
            &read(&dir.join("clocks.log"))?,
            &read(&dir.join("actual.sdc"))?,
        )?;
        println!(
            "{}",
            json!({"format":"xumi-clock-model-v1","pair":model.pair(),"events":events,"clock_check":clocks,
            "view":"digital","physical":"not_run","synthesis":"not_run"})
        );
    } else {
        let stage = Staging::new(&dir)?;
        for (name, content) in assets {
            fs::write(stage.products.join(name), content).map_err(|e| format!("{name}: {e}"))?;
        }
        stage.publish()?;
        println!("{}", model.pair());
    }
    Ok(ExitCode::SUCCESS)
}
