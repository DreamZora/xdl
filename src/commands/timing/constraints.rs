//! Logical timing expectations come from the elaborated design, not the STA log.
use super::*;
use serde::Serialize;

#[derive(Serialize)]
pub(super) struct Clock {
    pub period: i64,
    pub rising: i64,
    pub falling: i64,
    pub generated: bool,
    sources: Value,
}
#[derive(Serialize)]
pub(super) struct Port {
    pub direction: String,
    pub clock: String,
    pub min: i64,
    pub max: i64,
    pub reset: bool,
    pub source: Value,
}
#[derive(Serialize)]
pub(super) struct Chain {
    pub instance: String,
    pub key: String,
    file: Value,
    at: Value,
    pub first: String,
    pub waived: bool,
    pub signals: [String; 3],
    pub clocks: [String; 3],
    pub edges: [String; 3],
    pub cells: [String; 3],
}
pub(super) struct Intent {
    pub top: String,
    pub clocks: BTreeMap<String, Clock>,
    pub ports: BTreeMap<String, Port>,
    port_order: Vec<String>,
    pub chains: Vec<Chain>,
    pub spec: Value,
    pub crossing: bool,
}

pub(super) fn fs_value(value: &str) -> Result<i64> {
    fn parse(value: &str) -> Option<i64> {
        let (n, d): (i128, i128) = if let Some((a, b)) = value.split_once('/') {
            (a.parse().ok()?, b.parse().ok()?)
        } else if let Some((a, b)) = value.split_once('.') {
            if b.is_empty() || !b.bytes().all(|c| c.is_ascii_digit()) {
                return None;
            }
            let b = b.trim_end_matches('0');
            (
                format!("{a}{b}").parse().ok()?,
                10i128.checked_pow(b.len().try_into().ok()?)?,
            )
        } else {
            (value.parse().ok()?, 1)
        };
        let scaled = n.checked_mul(1_000_000)?;
        if d <= 0 || scaled % d != 0 {
            return None;
        }
        let result = i64::try_from(scaled / d).ok()?;
        (result.unsigned_abs() < (1u64 << 60)).then_some(result)
    }
    parse(value).ok_or_else(|| format!("E_PRECISION: expected exact femtoseconds, got {value} ns"))
}

pub(super) fn ns(value: i64) -> String {
    let n = value.unsigned_abs();
    format!(
        "{}{}.{:06}",
        if value < 0 { "-" } else { "" },
        n / 1_000_000,
        n % 1_000_000
    )
    .trim_end_matches('0')
    .trim_end_matches('.')
    .to_owned()
}
pub(super) fn label(name: &str, width: usize, bit: usize) -> String {
    if width == 1 {
        name.to_owned()
    } else {
        format!("{name}[{bit}]")
    }
}

pub(super) fn control<'a>(
    mut path: &str,
    mut port: &'a str,
    meta: &Value,
    graph: &'a Value,
) -> Result<&'a str> {
    while let Some((parent, instance)) = path.rsplit_once('.') {
        let unit = &graph["definitions"][string(&meta["paths"][parent])?];
        port = string(&unit["instances"][instance]["controls"][port])?;
        path = parent;
    }
    Ok(port)
}

fn relations(clocks: &BTreeMap<String, Clock>, spec: &Value, crossing: bool) -> Result<()> {
    if spec.is_null() {
        ensure!(clocks.len() == 1, "E_CLOCK: expected one primary clock");
        return Ok(());
    }
    let src = string(&spec["source"])?;
    let dst = string(&spec["target"])?;
    ensure!(
        clocks.len() == 2 && src != dst && clocks.contains_key(src) && clocks.contains_key(dst),
        "E_CLOCK: expected exactly {src} and {dst}"
    );
    let mut expected = vec!["kind", "source", "target"];
    match string(&spec["kind"])? {
        "unknown" => (),
        "asynchronous" => expected.extend(["waive", "reason"]),
        "related" if !crossing => expected.push("reason"),
        "generated" if crossing => {
            expected.push("divide_by");
            ensure!(
                spec["divide_by"] == 2
                    && clocks[dst].period == 2 * clocks[src].period
                    && clocks
                        .values()
                        .all(|c| c.rising == 0 && c.period == 2 * c.falling),
                "E_GENERATED: expected zero phase, half duty and divide by two"
            );
        }
        other => return Err(format!("E_RELATION: unsupported relation {other}")),
    }
    if !crossing && spec.get("resets").is_some() {
        expected.push("resets");
    }
    ensure!(
        expected.len() == object(spec)?.len() && expected.iter().all(|k| spec.get(k).is_some()),
        "E_RELATION: expected {expected:?}"
    );
    if expected.contains(&"reason") {
        ensure!(
            !string(&spec["reason"])?.trim().is_empty(),
            "E_RELATION: missing reason"
        );
    }
    Ok(())
}

impl Intent {
    pub fn new(meta: &Value, graph: &Value, spec: Value, crossing: bool) -> Result<Self> {
        let top = id(string(&meta["top"])?)?.to_owned();
        let timing = &meta["timing"];
        ensure!(
            timing["format"] == "xumi-timing-v1"
                && timing["level"] == "L0"
                && timing["scenario"] == "default"
                && timing["instance"] == top
                && timing["sta"] == "not_run"
                && timing["clock_relations"] == "unverified"
                && array(&timing["exceptions"])?.is_empty(),
            "E_UNSUPPORTED: expected L0 default without exceptions"
        );
        ensure!(
            array(&timing["unconstrained_clocks"])?.is_empty(),
            "E_CLOCK: unconstrained clock {}",
            timing["unconstrained_clocks"]
        );
        let mut clocks = BTreeMap::new();
        for row in array(&timing["clocks"])? {
            let name = id(string(&row["port"])?)?;
            let mut time = [0; 3];
            for (i, k) in ["period_ns", "rise_ns", "fall_ns"].iter().enumerate() {
                time[i] = fs_value(string(&row[k])?)?;
            }
            let [period, rising, falling] = time;
            ensure!(
                row["bit"] == 0
                    && row["direction"] == "input"
                    && 0 <= rising
                    && rising < falling
                    && falling < period,
                "E_CLOCK: invalid waveform {name}"
            );
            let generated = spec["kind"] == "generated" && spec["target"] == name;
            ensure!(
                clocks
                    .insert(
                        name.into(),
                        Clock {
                            period,
                            rising,
                            falling,
                            generated,
                            sources: row["sources"].clone()
                        }
                    )
                    .is_none(),
                "E_CLOCK: duplicate {name}"
            );
        }
        relations(&clocks, &spec, crossing)?;
        let mut intent = Self {
            top,
            clocks,
            ports: BTreeMap::new(),
            port_order: Vec::new(),
            chains: vec![],
            spec,
            crossing,
        };
        if crossing {
            ensure!(
                array(&timing["io_budgets"])?.is_empty(),
                "E_TIMING: clockpaths excludes I/O budgets"
            );
        } else {
            intent.budgets(meta, graph)?;
        }
        intent.domains(meta, graph)?;
        Ok(intent)
    }

    fn budgets(&mut self, meta: &Value, graph: &Value) -> Result<()> {
        let timing = &meta["timing"];
        let mut rows = array(&timing["io_budgets"])?.to_vec();
        if let Some(resets) = self.spec.get("resets") {
            for (port, reset) in object(resets)? {
                ensure!(
                    object(reset)?.len() == 3
                        && ["clock", "min_ns", "max_ns"]
                            .iter()
                            .all(|k| reset[k].is_string()),
                    "E_BUDGET: invalid reset {port}"
                );
                rows.push(json!({"port":port,"reset":true,"clock":reset["clock"],"direction":"input","width":1,"edge":"rising",
                    "min_ns":reset["min_ns"],"max_ns":reset["max_ns"]}));
            }
        }
        let unit = &graph["definitions"][&self.top];
        let mut remaining = BTreeSet::new();
        for (name, row) in object(&unit["signals"])? {
            if row["role"] != "input" && row["role"] != "output" {
                continue;
            }
            if row["port_role"] == "clock" {
                ensure!(
                    self.clocks.contains_key(name) && row["width"] == 1,
                    "E_CLOCK: expected scalar clock {name}"
                );
            } else {
                remaining.insert(id(name)?);
            }
        }
        for io in rows {
            let name = string(&io["port"])?;
            let signal = &unit["signals"][name];
            let clock = string(&io["clock"])?;
            let reset = signal["port_role"] == "reset";
            let width = usize_value(&io["width"])?;
            ensure!(
                remaining.remove(name)
                    && io["direction"] == signal["role"]
                    && signal["width"] == io["width"]
                    && self.clocks.contains_key(clock)
                    && io["edge"] == "rising"
                    && reset == (io["reset"] == true),
                "E_BUDGET: {name}: duplicate or wrong direction, clock, role, width or edge"
            );
            if let Some(domain) = signal["domain"].as_str() {
                ensure!(
                    unit["domains"][domain]["clock"] == clock,
                    "E_BUDGET: {name}: expected domain {domain}"
                );
            }
            let min = fs_value(string(&io["min_ns"])?)?;
            let max = fs_value(string(&io["max_ns"])?)?;
            ensure!(min <= max, "E_BUDGET: {name}: min exceeds max");
            for bit in 0..width {
                let port = Port {
                    direction: string(&io["direction"])?.into(),
                    clock: clock.into(),
                    min,
                    max,
                    reset,
                    source: {
                        let mut source = signal["at"].clone();
                        source["file"] = unit["source"].clone();
                        source["signal"] =
                            json!(format!("{}.{}", self.top, label(name, width, bit)));
                        source
                    },
                };
                let pin = label(name, width, bit);
                self.port_order.push(pin.clone());
                self.ports.insert(pin, port);
            }
        }
        ensure!(
            remaining.is_empty(),
            "E_BUDGET: missing I/O min/max for {remaining:?}"
        );
        Ok(())
    }

    fn domains(&mut self, meta: &Value, graph: &Value) -> Result<()> {
        let mut waivers = BTreeSet::new();
        if self.spec["kind"] == "asynchronous" {
            for name in array(&self.spec["waive"])? {
                ensure!(waivers.insert(string(name)?), "E_WAIVER: duplicate {name}");
            }
            ensure!(
                !waivers.is_empty(),
                "E_WAIVER: specify exact source -> first-stage paths"
            );
        }
        for (path, key) in object(&meta["paths"])? {
            let unit = &graph["definitions"][string(key)?];
            if !self.crossing {
                ensure!(unit["latch"].is_null(), "E_UNMODELED: {path}: latch");
                ensure!(
                    self.spec.is_null() || entries(&unit["memories"]).next().is_none(),
                    "E_UNMODELED: {path}: memory arcs"
                );
                for (name, d) in entries(&unit["domains"]) {
                    let clock = control(path, string(&d["clock"])?, meta, graph)?;
                    ensure!(
                        self.clocks.contains_key(clock) && d["edge"] == "rising",
                        "E_UNMODELED: {path}.{name}: expected rising primary clock"
                    );
                    if !d["reset"].is_null() {
                        ensure!(!self.spec.is_null() && d["reset"]["mode"]=="sync","E_UNMODELED: {path}.{name}: reset recovery/removal or unsupported reset");
                        let reset = control(path, string(&d["reset"]["signal"])?, meta, graph)?;
                        ensure!(
                            self.ports
                                .get(reset)
                                .is_some_and(|p| p.reset && p.clock == clock),
                            "E_RESET: {path}.{name}: expected {reset} synchronous to {clock}"
                        );
                    }
                }
            }
            for (name, sync) in entries(&unit["sync_level"]) {
                let key = format!("{path}.{name}");
                ensure!(
                    !self.spec.is_null()
                        && array(&sync["stages"])?.len() == 2
                        && sync["stages"][1] == *name,
                    "E_CHAIN: {key}: expected two synchronization stages"
                );
                let signals = [
                    string(&sync["source"])?.to_string(),
                    string(&sync["stages"][0])?.to_string(),
                    name.to_string(),
                ];
                let mut clocks = [const { String::new() }; 3];
                let mut edges = [const { String::new() }; 3];
                for (i, obj) in signals.iter().enumerate() {
                    let row = &unit["signals"][obj];
                    ensure!(
                        row["width"] == 1
                            && (row["role"] == "register" || row["role"] == "released"),
                        "E_CHAIN: {key}: not a scalar register {obj}"
                    );
                    let domain = &unit["domains"][string(&row["domain"])?];
                    clocks[i] = control(path, string(&domain["clock"])?, meta, graph)?.to_owned();
                    edges[i] = string(&domain["edge"])?.into();
                    ensure!(
                        self.clocks.contains_key(&clocks[i])
                            && matches!(edges[i].as_str(), "rising" | "falling"),
                        "E_DOMAIN: {key}"
                    );
                }
                ensure!(
                    clocks[0] != clocks[1] && clocks[1] == clocks[2] && edges[1] == edges[2],
                    "E_DOMAIN: {key}: {clocks:?} {edges:?}"
                );
                let first = format!("{path}.{} -> {path}.{}", signals[0], signals[1]);
                let waived = waivers.remove(first.as_str());
                self.chains.push(Chain {
                    instance: path.into(),
                    key,
                    file: unit["source"].clone(),
                    at: sync["at"].clone(),
                    signals,
                    clocks,
                    edges,
                    first,
                    waived,
                    cells: [const { String::new() }; 3],
                });
            }
        }
        ensure!(
            self.spec.is_null() || !self.chains.is_empty(),
            "E_CHAIN: no two-stage synchronization paths"
        );
        ensure!(
            waivers.is_empty(),
            "E_WAIVER: expected only first-stage paths, got {waivers:?}"
        );
        Ok(())
    }

    pub fn sdc(&self, profile: &Profile, readback: Option<u32>) -> Result<String> {
        let mut lines = Vec::new();
        let r = &profile.primitive;
        let render = |value: i64, scale: f32| match readback {
            Some(12) => {
                let stored = (value as f64 / 1e6 * f64::from(scale)) as f32;
                format!("{:.12}", stored / scale)
            }
            Some(_) => format!("{:.6}", value as f64 / 1e6),
            None => ns(value),
        };
        let time = |value| render(value, 1e-9);
        // OpenSTA 2.0.17 writes waveform edge lists in seconds times 10^9,
        // but scalar periods and delays are divided by a binary32 unit.
        let edge = |value: i64| {
            if readback == Some(12) {
                let stored = (value as f64 / 1e6 * f64::from(1e-9f32)) as f32;
                format!("{:.12}", (f64::from(stored) * 1e9) as f32)
            } else {
                time(value)
            }
        };
        let top = if self.crossing {
            "XumiClockBoard"
        } else {
            &self.top
        };
        if readback.is_some() {
            lines.push(format!("current_design {top}"));
        }
        for (name, c) in &self.clocks {
            if !c.generated {
                lines.push(format!("create_clock -name {name} -period {} -waveform {{{} {}}} [get_ports {{{name}}}]",time(c.period),edge(c.rising),edge(c.falling)));
            }
        }
        for (name, c) in &self.clocks {
            if c.generated {
                lines.push(format!("create_generated_clock -name {name} -source [get_pins {{divider/{}}}] -divide_by 2 [get_pins {{divider/{}}}]",r.clock,r.output));
            }
        }
        let transition = time(fs_value(&profile.toolchain.input_transition_ns)?);
        let load = render(fs_value(&profile.toolchain.output_load_pf)?, 1e-12);
        // Preserve the original single-clock canonical constraint bytes.
        let grouped = readback.is_none() && self.spec.is_null();
        for name in &self.port_order {
            let port = &self.ports[name];
            let selector = format!("[get_ports {{{name}}}]");
            let cmd = format!("set_{}_delay", port.direction);
            let clock = &port.clock;
            for (mode, value) in [("min", port.min), ("max", port.max)] {
                let value = time(value);
                if readback.is_some() {
                    if mode == "max" && port.max == port.min {
                        continue;
                    }
                    let option = if port.min == port.max {
                        String::new()
                    } else {
                        format!(" -{mode}")
                    };
                    lines.push(format!("{cmd} {value} -clock [get_clocks {{{clock}}}]{option} -add_delay {selector}"));
                } else {
                    lines.push(format!("{cmd} -clock {clock} -{mode} {value} {selector}"));
                }
            }
            if grouped {
                continue;
            }
            if port.direction == "input" {
                lines.push(format!("set_input_transition {transition} {selector}"));
            } else {
                let flag = if readback.is_some() { "-pin_load " } else { "" };
                lines.push(format!("set_load {flag}{load} {selector}"));
            }
        }
        if grouped {
            for (role, cmd, value) in [
                ("input", "set_input_transition", transition),
                ("output", "set_load", load),
            ] {
                let pins = self
                    .port_order
                    .iter()
                    .filter(|pin| self.ports[*pin].direction == role)
                    .map(String::as_str)
                    .collect::<Vec<_>>()
                    .join(" ");
                if !pins.is_empty() {
                    lines.push(format!("{cmd} {value} [get_ports {{{pins}}}]"));
                }
            }
        }
        let prefix = if self.crossing { "dut/" } else { "" };
        for chain in self.chains.iter().filter(|c| c.waived) {
            lines.push(format!("set_false_path -from [get_pins {{{prefix}{}/{}}}] -to [get_pins {{{prefix}{}/{}}}]",chain.cells[0],r.clock,chain.cells[1],r.data));
        }
        Ok(lines.join("\n") + "\n")
    }
}
