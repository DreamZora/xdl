//! A second output domain, active hard-block timing arcs and both halves
//! of each crossing, from the *same* mapped and routed extension delivery.
use super::*;
use crate::commands::{
    coverage::{
        contract::{Block, Contract, Joint},
        decode, digest,
    },
    physical::source,
};

struct Audit<'a> {
    route: &'a Route,
    drivers: Drivers<'a>,
    report: &'a Report,
    primary: &'a Timing,
    secondary: &'a Timing,
    missing: Vec<String>,
}

impl Audit<'_> {
    fn signal(&self, name: &str) -> Result<u64, String> {
        let bits = &self
            .route
            .netnames
            .get(name)
            .ok_or_else(|| format!("missing routed net {name}"))?
            .bits;
        scalar(bits, name)
    }

    fn driver(&self, net: u64) -> Result<Pin<'_>, String> {
        let Some(&[pin]) = self.drivers.get(&net).map(Vec::as_slice) else {
            return Err(format!("missing or ambiguous driver on net {net}"));
        };
        Ok(pin)
    }

    fn capture(&mut self, cell: &str, pin: &str, from: &str, to: &str) -> Result<(), String> {
        let net = self.route.cells[cell].input(pin)?;
        let driver = self.driver(net)?;
        let mut matched = false;
        for path in &self.report.detailed_net_timings {
            for sink in &path.endpoints {
                if sink.cell != cell || sink.port != pin || path.event != from || sink.event != to {
                    continue;
                }
                let [lo, hi] = sink.delay;
                if matched
                    || (path.driver.as_str(), path.port.as_str()) != driver
                    || lo < 0.
                    || hi < lo
                {
                    return Err(format!(
                        "unexpected driver, duplicate or invalid timing at {cell}.{pin}"
                    ));
                }
                matched = true;
            }
        }
        if !matched {
            self.missing.push(format!("{cell}.{pin}: {from} -> {to}"));
        }
        Ok(())
    }

    fn crossing(&mut self, unit: &Value, name: &str, input: &str) -> Result<Value, String> {
        let signal = &unit["signals"][name];
        let sync = &signal["synchronizer"];
        let src = sync["input"].as_str().ok_or("missing synchronizer input")?;
        let first = sync["stages"][0]
            .as_str()
            .ok_or("missing first synchronizer stage")?;
        if signal["role"] != "sync_level" || sync["stages"][1] != name || first == name {
            return Err(format!("expected two-stage synchronizer {name}"));
        }
        let cells = [src, first, name];
        let mut last: Option<(u64, String)> = None;
        let mut receipt = vec![];
        for (i, net) in cells.into_iter().enumerate() {
            let spec = if i == 0 { self.primary } else { self.secondary };
            let output = self.signal(net)?;
            let (driver, port) = self.driver(output)?;
            let cell = &self.route.cells[driver];
            let cap = &spec.capture;
            if port != cap.output
                || cell.r#type != cap.r#type
                || !subset(&cell.parameters, &cap.parameters)
                || cell.input(&cap.clock)? != self.signal(&spec.clock)?
            {
                return Err(format!("invalid {net} register or clock"));
            }
            let driver = driver.to_owned();
            let event = format!("{} {}", spec.edge, spec.clock);
            if let Some((prior, from)) = last {
                if cell.input(input)? != prior {
                    return Err(format!("wrong synchronizer connection to {driver}.{input}"));
                }
                self.capture(&driver, input, &from, &event)?;
            }
            receipt.push(json!({"net":net, "register":driver, "event":event}));
            last = Some((output, event));
        }
        Ok(
            json!({"name":name,"source":unit["source"],"declaration":signal["source"],"stages":receipt}),
        )
    }

    fn check_inputs(
        &self,
        spec: &Block,
        mapped: &Value,
        raw: &Value,
        cell: &Cell,
    ) -> Result<(), String> {
        for bus in &spec.inputs {
            let bits = raw["connections"][&bus.bus]
                .as_array()
                .ok_or("missing mapped bus")?;
            let wires = mapped["netnames"][&bus.net]["bits"]
                .as_array()
                .ok_or("missing bus source")?;
            if bus.count == 0
                || bus.count > bits.len()
                || bus.low.saturating_add(bus.count) > wires.len()
            {
                return Err(format!("invalid bus selection {}", bus.bus));
            }
            for (i, bit) in bits.iter().enumerate() {
                let pin = format!("{}{i}", bus.prefix);
                if i < bus.count {
                    let name = format!("{}[{}]", bus.net, bus.low + i);
                    if bit.as_u64().is_none()
                        || bit != &wires[bus.low + i]
                        || cell.input(&pin)? != self.signal(&name)?
                    {
                        return Err(format!("wrong operand on {pin}, expected {name}"));
                    }
                } else if bit != "0" || !cell.connections.get(&pin).is_some_and(Vec::is_empty) {
                    return Err(format!("unexpected padding on {pin}"));
                }
            }
        }
        Ok(())
    }

    fn block(
        &mut self,
        spec: &Block,
        mapping: &Value,
        mapped: &Value,
        sdf: &str,
    ) -> Result<Value, String> {
        // This version accepts a single, unambiguous origin per capability.
        let op = &spec.operation;
        let operations = mapping["operations"][op]
            .as_array()
            .ok_or("missing operations")?;
        let matches = mapping["matches"][op]
            .as_object()
            .ok_or("missing mapped blocks")?;
        if operations.len() != 1 || matches.len() != 1 {
            return Err(format!("ambiguous {op} origin"));
        }
        let (name, hit) = matches.iter().next().unwrap();
        let packed = format!("{name}{}", spec.suffix);
        let cell = self
            .route
            .cells
            .get(&packed)
            .ok_or_else(|| format!("missing block {packed}"))?;
        let raw = &mapped["cells"][name];
        let parameters = raw["parameters"]
            .as_object()
            .ok_or("missing mapped block parameters")?;
        if cell.r#type != spec.r#type
            || hit["live_bits"] != spec.width
            || !subset(&cell.parameters, &spec.parameters)
            || spec.width > cell.connections.len()
            || parameters.iter().any(|(k, v)| {
                v.as_str().is_none() || v.as_str() != cell.parameters.get(k).map(String::as_str)
            })
        {
            return Err(format!(
                "wrong mode, live width or initialization on {packed}"
            ));
        }
        self.check_inputs(spec, mapped, raw, cell)?;
        let event = format!("{} {}", self.primary.edge, self.primary.clock);
        for clk in &spec.clocks {
            if cell.input(clk)? != self.signal(&self.primary.clock)? {
                return Err(format!("wrong {packed}.{clk} clock"));
            }
        }
        let arcs = sdf::delays(sdf, &packed, &spec.r#type)?;
        let mut data_pins = 0;
        let mut observed_checks = 0;
        let mut observed_pins = 0;
        for group in &spec.pins {
            for pin in &group.ports {
                let before = self.missing.len();
                self.capture(
                    &packed,
                    pin,
                    if group.external { "<async>" } else { &event },
                    &event,
                )?;
                observed_pins += usize::from(self.missing.len() == before);
                data_pins += 1;
                for edge in ["posedge", "negedge"] {
                    if arcs.checks.contains(&(
                        edge.to_owned(),
                        pin.to_owned(),
                        self.primary.edge.clone(),
                        group.clock.clone(),
                    )) {
                        observed_checks += 1;
                    } else {
                        self.missing.push(format!(
                            "{packed}.{pin} {edge} -> {} {}",
                            self.primary.edge, group.clock
                        ));
                    }
                }
            }
        }

        let mut required = 0;
        let mut observed = 0;
        for (input, first) in &spec.first {
            cell.input(input)?;
            for i in *first..spec.width {
                let output = format!("{}{i}", spec.output);
                if self.driver(cell.wire(&output)?)? != (packed.as_str(), output.as_str()) {
                    return Err(format!("wrong {packed}.{output} output"));
                }
                required += 1;
                if let Some(ps) = arcs.paths.get(&(input.clone(), output.clone())) {
                    for path in &self.report.critical_paths {
                        for seg in &path.path {
                            if seg.from.cell == packed
                                && seg.from.port == *input
                                && seg.to.port == output
                                && seg.r#type == "logic"
                                && (seg.delay * 1000.).round_ties_even() as u64 != *ps
                            {
                                return Err(format!("critical segment disagrees with SDF {packed}.{input}->{output}"));
                            }
                        }
                    }
                    observed += 1;
                } else {
                    self.missing.push(format!("{packed}.{input}->{output}"));
                }
            }
        }
        Ok(
            json!({"packed":packed,"mapped":name,"source":operations[0],"live_bits":spec.width,
            "required_pins":data_pins,"observed_pins":observed_pins,
            "required_checks":2*data_pins,"observed_checks":observed_checks,
            "required_arcs":required,"observed_arcs":observed}),
        )
    }
}

pub(in crate::commands::coverage) fn assess(
    plan: &Contract,
    joint: &Joint,
    ports: &Fields<Port>,
    routed: &Routed,
    report: &Report,
    raw: &BTreeMap<&str, Vec<u8>>,
) -> Result<Value, String> {
    let mut secondary = plan.timing.clone();
    secondary.port.clone_from(&joint.secondary.port);
    secondary.width = joint.secondary.width;
    secondary.clock.clone_from(&joint.secondary.clock);
    let second = timing(&secondary, ports, routed, report)?;
    let route = &routed.modules["top"];
    let mut audit = Audit {
        route,
        drivers: route.drivers()?,
        report,
        primary: &plan.timing,
        secondary: &secondary,
        missing: Vec::new(),
    };
    let mapped: Value = decode("mapped", &raw["netlist"])?;
    let mapping: Value = decode("mapping", &raw["mapping"])?;
    let source: Value = decode("source", &raw["source"])?;
    let unit = &source["definitions"][&plan.top];
    if mapping["format"] != "xumi-mapping-v1"
        || mapping["top"] != plan.top
        || mapping["artifacts"]["mapped.json"] != digest(&raw["netlist"])
        || source["top"] != plan.top
        || !unit["source"].is_string()
    {
        return Err("mapping report, top or source map mismatch".into());
    }
    let sdf = std::str::from_utf8(&raw["sdf"]).map_err(|e| e.to_string())?;
    let mut blocks = Fields::new();
    for b in &joint.blocks {
        blocks.insert(
            b.operation.clone(),
            audit.block(b, &mapping, &mapped["modules"][&plan.top], sdf)?,
        );
    }
    let mut crossings = Vec::new();
    for crossing in &joint.crossings {
        crossings.push(audit.crossing(unit, &crossing.signal, &crossing.input)?);
    }
    let raw_report: Value = decode("report", &raw["report"])?;
    let raw_route: Value = decode("routed", &raw["routed"])?;
    let mut critical = Fields::new();
    for path in raw_report["critical_paths"]
        .as_array()
        .ok_or("missing critical paths")?
    {
        if path["from"] == path["to"] && path["from"].is_string() {
            let locations = source::trace(&joint.origin, &source, &mapped, &raw_route, path)?;
            let event = path["from"].as_str().unwrap();
            for end in ["start", "end"] {
                if locations[end]["status"] == "unresolved" {
                    audit.missing.push(format!("unresolved {event} {end}"));
                }
            }
            critical.insert(event.to_string(), locations);
        }
    }
    Ok(json!({
        "secondary":second, "blocks":blocks, "crossings":crossings,
        "missing":audit.missing, "critical_sources":critical,
        "hold":"not_checked", "external_io":"not_checked"
    }))
}
