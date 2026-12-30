//! The denominator comes from the routed output bits, never from the STA report.
mod joint;
mod sdf;
use super::{contract::Timing, Fields};
pub(super) use joint::assess;
use serde::Deserialize;
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};

#[derive(Deserialize)]
pub(super) struct Port {
    direction: String,
    bits: Vec<Value>,
}

#[derive(Deserialize)]
struct Net {
    bits: Vec<Value>,
}

#[derive(Deserialize)]
struct Cell {
    r#type: String,
    port_directions: Fields<String>,
    connections: Fields<Vec<Value>>,
    #[serde(default)]
    parameters: Fields<String>,
}

#[derive(Deserialize)]
pub(super) struct Routed {
    modules: Fields<Route>,
}

#[derive(Deserialize)]
struct Route {
    ports: Fields<Port>,
    settings: Fields<String>,
    netnames: Fields<Net>,
    cells: Fields<Cell>,
}

#[derive(Deserialize)]
pub(super) struct Report {
    #[serde(default)]
    detailed_net_timings: Vec<NetTiming>,
    #[serde(default)]
    fmax: Fields<Fmax>,
    #[serde(default)]
    critical_paths: Vec<Critical>,
}

#[derive(Deserialize)]
struct NetTiming {
    driver: String,
    port: String,
    event: String,
    endpoints: Vec<Endpoint>,
}

#[derive(Deserialize)]
struct Endpoint {
    cell: String,
    port: String,
    event: String,
    delay: [f64; 2],
}

#[derive(Deserialize)]
struct Fmax {
    achieved: f64,
    constraint: f64,
}

#[derive(Deserialize)]
struct Critical {
    from: String,
    to: String,
    path: Vec<Segment>,
}

#[derive(Deserialize)]
struct Segment {
    r#type: String,
    delay: f64,
    from: Location,
    to: Location,
}

#[derive(Deserialize, PartialEq)]
struct Location {
    cell: String,
    port: String,
    loc: Option<Vec<i64>>,
}

type Pin<'a> = (&'a str, &'a str);
type Drivers<'a> = BTreeMap<u64, Vec<Pin<'a>>>;

fn subset(got: &Fields<String>, required: &Fields<String>) -> bool {
    required
        .iter()
        .all(|(key, value)| got.get(key) == Some(value))
}

fn scalar(bits: &[Value], name: &str) -> Result<u64, String> {
    if let [bit] = bits {
        if let Some(net) = bit.as_u64() {
            return Ok(net);
        }
    }
    Err(format!("expected a connected scalar net at {name}"))
}

impl Cell {
    fn wire(&self, port: &str) -> Result<u64, String> {
        let bits = self
            .connections
            .get(port)
            .ok_or_else(|| format!("missing pin {}.{port}", self.r#type))?;
        scalar(bits, port)
    }

    fn input(&self, port: &str) -> Result<u64, String> {
        if self.port_directions.get(port).map(String::as_str) != Some("input") {
            return Err(format!("expected input pin {}.{port}", self.r#type));
        }
        self.wire(port)
    }
}

impl Route {
    fn drivers(&self) -> Result<Drivers<'_>, String> {
        let mut index = Drivers::new();
        for (name, cell) in &self.cells {
            for (port, bits) in &cell.connections {
                match cell.port_directions.get(port).map(String::as_str) {
                    Some("output" | "inout") => {
                        for bit in bits.iter().filter_map(Value::as_u64) {
                            index.entry(bit).or_default().push((name, port));
                        }
                    }
                    Some("input") => {}
                    _ => return Err(format!("invalid direction at {name}.{port}")),
                }
            }
        }
        Ok(index)
    }

    fn endpoints<'a>(
        &'a self,
        spec: &'a Timing,
        drivers: &Drivers<'a>,
    ) -> Result<BTreeMap<Pin<'a>, u64>, String> {
        let clock = self
            .netnames
            .get(&spec.clock)
            .ok_or_else(|| format!("missing routed clock {}", spec.clock))?;
        let clock = scalar(&clock.bits, &spec.clock)?;
        let cap = &spec.capture;
        let mut registers = BTreeSet::new();
        let mut pins = BTreeMap::new();
        for (index, bit) in self.ports[&spec.port].bits.iter().enumerate() {
            let trace = |net: u64, kind: &str, output: &str| {
                let Some(&[(name, port)]) = drivers.get(&net).map(Vec::as_slice) else {
                    return Err(format!(
                        "missing or ambiguous output driver at {}[{index}]",
                        spec.port
                    ));
                };
                let cell = &self.cells[name];
                if cell.r#type != kind || port != output {
                    return Err(format!(
                        "unexpected {name}.{port} at {}[{index}]; expected {kind}.{output}",
                        spec.port
                    ));
                }
                Ok((name, cell))
            };
            let mut net = bit
                .as_u64()
                .ok_or_else(|| format!("unconnected {}[{index}]", spec.port))?;
            for step in &spec.through {
                let (_, cell) = trace(net, &step.r#type, &step.output)?;
                net = cell.input(&step.input)?;
            }
            let (name, cell) = trace(net, &cap.r#type, &cap.output)?;
            if !registers.insert(name)
                || !subset(&cell.parameters, &cap.parameters)
                || cell.input(&cap.clock)? != clock
            {
                return Err(format!("unexpected capture register {name}"));
            }
            let before = pins.len();
            for port in &cap.data {
                if cell
                    .connections
                    .get(port)
                    .is_some_and(|bits| !bits.is_empty())
                {
                    pins.insert((name, port.as_str()), cell.input(port)?);
                }
            }
            if before == pins.len() {
                return Err(format!("no capture data at {name}"));
            }
        }
        Ok(pins)
    }

    fn wire(&self, point: &Location) -> Result<u64, String> {
        let cell = self
            .cells
            .get(&point.cell)
            .ok_or_else(|| format!("unknown critical path cell {}", point.cell))?;
        cell.wire(&point.port)
    }

    fn critical(
        &self,
        result: &mut Value,
        path: &[Segment],
        mhz: f64,
        hz: u64,
    ) -> Result<bool, String> {
        if path.is_empty()
            || path[0].r#type != "clk-to-q"
            || path[path.len() - 1].r#type != "setup"
            || path.windows(2).any(|pair| pair[0].to != pair[1].from)
        {
            return Err("disconnected critical path".into());
        }
        let mut delay_ps = 0.0;
        for segment in path {
            let a = self.wire(&segment.from)?;
            let b = self.wire(&segment.to)?;
            match segment.r#type.as_str() {
                "routing" if a == b => {}
                "routing" => return Err("critical path does not follow routed nets".into()),
                "clk-to-q" | "logic" | "setup" if segment.from.cell == segment.to.cell => {}
                _ => return Err("unsupported critical path segment".into()),
            }
            if segment.delay < 0.0 || !segment.delay.is_finite() {
                return Err("invalid critical path delay".into());
            }
            delay_ps += (segment.delay * 1000.0).round_ties_even();
        }
        if !mhz.is_finite()
            || mhz <= 0.0
            || delay_ps <= 0.0
            || !delay_ps.is_finite()
            || (delay_ps - 1e6 / mhz).abs() >= 1.0
        {
            return Err("critical path sum mismatch".into());
        }
        let slack_ps = 1e12 / hz as f64 - delay_ps;
        result["critical_ps"] = json!(delay_ps as u64);
        result["slack_ps"] = json!((slack_ps * 1e3).round_ties_even() / 1e3);
        result["achieved_mhz"] = json!((mhz * 1e6).round_ties_even() / 1e6);
        result["critical_start"] = json!(path[0].from.cell);
        result["critical_end"] = json!(path[path.len() - 1].to.cell);
        Ok(slack_ps >= 0.0)
    }
}

pub(super) fn timing(
    spec: &Timing,
    mapped: &Fields<Port>,
    routed: &Routed,
    report: &Report,
) -> Result<Value, String> {
    let route = routed
        .modules
        .get("top")
        .ok_or("missing routed module top")?;
    let settings = &route.settings;
    if !subset(settings, &spec.settings)
        || settings
            .get("route")
            .and_then(|s| u64::from_str_radix(s, 2).ok())
            != Some(1)
    {
        return Err("wrong target or incomplete routing".into());
    }
    for ports in [mapped, &route.ports] {
        if !ports
            .get(&spec.port)
            .is_some_and(|p| p.direction == "output" && p.bits.len() == spec.width)
        {
            return Err(format!("expected {}-bit output {}", spec.width, spec.port));
        }
    }

    let drivers = route.drivers()?;
    let pins = route.endpoints(spec, &drivers)?;
    let event = format!("{} {}", spec.edge, spec.clock);
    let mut observed = BTreeSet::new();
    let mut covered = BTreeSet::new();
    for net in &report.detailed_net_timings {
        for end in &net.endpoints {
            let key = (end.cell.as_str(), end.port.as_str());
            let Some(wire) = pins.get(&key) else {
                continue;
            };
            if net.event != event || end.event != event {
                continue;
            }
            let driver = (net.driver.as_str(), net.port.as_str());
            if drivers.get(wire).map(Vec::as_slice) != Some(&[driver])
                || route.cells[&net.driver].wire(&net.port)? != *wire
            {
                return Err(format!("wrong driver at {}.{}", end.cell, end.port));
            }
            let [low, high] = end.delay;
            if !low.is_finite() || !high.is_finite() || low < 0.0 || high < low {
                return Err(format!("invalid delay at {}.{}", end.cell, end.port));
            }
            if !observed.insert(key) {
                return Err(format!("duplicate endpoint {}.{}", end.cell, end.port));
            }
            covered.insert(&end.cell);
        }
    }
    let missing: Vec<_> = pins
        .keys()
        .filter(|pin| !observed.contains(*pin))
        .map(|(cell, port)| json!({"cell": cell,"port": port}))
        .collect();
    let mut result = json!({
        "event": event,
        "frequency_hz": spec.frequency_hz,
        "registers": spec.width,
        "registers_with_paths": covered.len(),
        "required_pins": pins.len(),
        "measured_pins": observed.len(),
        "missing": missing,
    });
    let hz = spec.frequency_hz as f64;
    let target = settings
        .get("target_freq")
        .and_then(|s| s.parse::<f64>().ok())
        .filter(|n| n.is_finite())
        .ok_or("missing or invalid target_freq")?;
    let freq = report.fmax.get(&spec.clock);
    let mut paths = report
        .critical_paths
        .iter()
        .filter(|p| p.from == event && p.to == event);
    let status = if target != hz || freq.is_some_and(|f| f.constraint * 1e6 != hz) {
        "wrong_frequency"
    } else if let (Some(f), Some(critical)) = (freq, paths.next()) {
        if paths.next().is_some() {
            return Err(format!("ambiguous critical path for {event}"));
        }
        let met = route.critical(&mut result, &critical.path, f.achieved, spec.frequency_hz)?;
        if !missing.is_empty() {
            "incomplete"
        } else if met {
            "met"
        } else {
            "violated"
        }
    } else if observed.is_empty() {
        "uncovered"
    } else {
        "incomplete"
    };
    result["status"] = json!(status);
    Ok(result)
}
