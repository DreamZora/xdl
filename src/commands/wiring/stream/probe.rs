//! Two bounded probes against one checked plan, each starting from reset.
//! The first timestamps the first transfer. The second withholds ready,
//! then drains all accepted bits, independent of internal implementation.
use super::{location, End, Snapshot, Stream};
use num_bigint::BigUint;
use num_traits::{One, Zero};
use serde_json::{json, Value};
use std::collections::VecDeque;
use xdl::ir::Role;
use xdl::sim::{EventInterpreter, Observed, SimulationPlan, Values};

struct Pins {
    data: String,
    valid: String,
    ready: String,
}

impl Stream {
    fn pins(&self, unit: &Value, end: &End, source: bool) -> Result<Pins, String> {
        let role = if source { "sink" } else { "source" };
        let resolve = |member: &str, width: usize| {
            let field = format!("{}.{member}", end.port);
            let Some((key, meta)) = unit["interface_pins"]
                .as_object()
                .and_then(|pins| pins.iter().find(|(_, meta)| meta["path"] == field))
            else {
                return Err(format!(
                    "{}: missing interface field {field}",
                    location(unit, &unit["at"])
                ));
            };
            let signal = &unit["signals"][key];
            let pos = location(unit, &signal["at"]);
            let direction = if source != (member == "ready") {
                "input"
            } else {
                "output"
            };
            if meta["role"] != role
                || signal["direction"] != direction
                || signal["width"] != width
                || (member != "data" && signal["type"] != "bit")
            {
                return Err(format!(
                    "{field} at {pos}: expected {role} {direction} width {width}, got {} {} {}",
                    meta["role"], signal["direction"], signal["type"]
                ));
            }
            let domain = signal["domain"]
                .as_str()
                .ok_or_else(|| format!("{field} at {pos}: missing clock domain"))?;
            let d = &unit["domains"][domain];
            let rst = &d["reset"];
            if d["clock"] != end.clock
                || d["edge"] != "rising"
                || rst["mode"] != self.mode
                || rst["signal"] != self.reset
                || rst["active_high"] != true
            {
                return Err(format!(
                    "{field} at {pos}: expected rising({}) reset {} high({}), got {domain}: {d}",
                    end.clock, self.mode, self.reset
                ));
            }
            Ok(key.clone())
        };
        Ok(Pins {
            data: resolve("data", end.width)?,
            valid: resolve("valid", 1)?,
            ready: resolve("ready", 1)?,
        })
    }
}

struct Path<'a> {
    spec: &'a Stream,
    src: Pins,
    dst: Pins,
}

fn diagnostic(e: xdl::Error) -> String {
    format!(
        "{}:{}:{}: {}: {}",
        e.source.as_deref().unwrap_or("<design>"),
        e.at.line,
        e.at.column,
        e.code,
        e.message
    )
}

pub(super) fn measure(spec: &Stream, snapshot: &Snapshot) -> Result<Value, String> {
    let ir = &snapshot.ir;
    let unit = if ir["definitions"].is_null() {
        ir
    } else {
        &ir["definitions"][&snapshot.build.top]
    };
    let src = spec.pins(unit, &spec.from, true)?;
    let dst = spec.pins(unit, &spec.to, false)?;
    let input = &unit["signals"][&src.data];
    let output = &unit["signals"][&dst.data];
    if spec.from.width == spec.to.width
        && (input["type"] != output["type"] || input["layout"] != output["layout"])
    {
        return Err(format!(
            "payload type or layout differs between {} and {}",
            location(unit, &input["at"]),
            location(unit, &output["at"])
        ));
    }
    let path = Path { spec, src, dst };
    let plan = snapshot.build.simulation_plan().map_err(diagnostic)?;
    let latency = path.replay(plan, false)?;
    let occupied = path.replay(plan, true)?;
    if !(spec.latency[0]..=spec.latency[1]).contains(&latency.first) {
        return Err(format!(
            "expected latency {:?}, got {} target edges",
            spec.latency, latency.first
        ));
    }
    Ok(
        json!({"latency":latency.first,"capacity_at_least":occupied.held,
        "sent":occupied.sent, "delivered":occupied.delivered,
        "schedule":"paired_rising", "packing":"low_first"}),
    )
}

struct Transfers {
    first: usize,
    held: usize,
    sent: usize,
    delivered: usize,
}

fn rise(
    sim: &mut EventInterpreter<'_>,
    pins: &mut Values,
    spec: &Stream,
) -> Result<Observed, String> {
    let clocks = [&spec.from.clock, &spec.to.clock];
    for c in clocks {
        pins.get_mut(c).unwrap().set_zero();
    }
    sim.event_slots(pins).map_err(diagnostic)?;
    for c in clocks {
        pins.get_mut(c).unwrap().set_one();
    }
    Ok(sim.event_phases(pins).map_err(diagnostic)?.0)
}

impl Path<'_> {
    fn replay(&self, plan: &SimulationPlan, blocked: bool) -> Result<Transfers, String> {
        let s = self.spec;
        let mut sim = plan.event_interpreter().map_err(diagnostic)?;
        let mut pins: Values = plan
            .design()
            .signals
            .iter()
            .filter(|p| matches!(p.role, Role::Input))
            .map(|p| (p.name.clone(), BigUint::ZERO))
            .collect();
        pins.get_mut(&s.reset).unwrap().set_one();
        rise(&mut sim, &mut pins, s)?;
        pins.get_mut(&s.reset).unwrap().set_zero();
        // Release both domains and let a synchronized peer become visible.
        for _ in 0..8 {
            rise(&mut sim, &mut pins, s)?;
        }

        let group = s.group();
        let part = s.from.width.div_ceil(s.to.width);
        let goal = if blocked { s.capacity } else { 0 };
        let sent_goal = goal.max(4).next_multiple_of(group);
        let delivered_goal = sent_goal / group * part;
        let limit = 16 + 4 * (sent_goal + delivered_goal + s.latency[1]);
        let mut sent = 0;
        let mut delivered = 0;
        let mut offer_at = None;
        let mut first = None;
        let mut held = 0;
        let mut stalled = false;
        let mut expected = VecDeque::new();
        let mut pending = BigUint::ZERO;
        let mask = (BigUint::one() << s.from.width) - 1u8;
        let output_mask = (BigUint::one() << s.to.width) - 1u8;
        for edge in 0..limit {
            let can_send = sent < sent_goal;
            let ready = sent >= goal;
            // Only accepted transfers change the offered payload.
            let data = match sent {
                0 => mask.clone(),
                1 => BigUint::ZERO,
                2 => BigUint::one() << (s.from.width - 1),
                _ => BigUint::from(sent) & &mask,
            };
            pins.insert(self.src.valid.clone(), can_send.into());
            pins.insert(self.src.data.clone(), data.clone());
            pins.insert(self.dst.ready.clone(), ready.into());
            let outputs = rise(&mut sim, &mut pins, s)?;
            let known = |key: &str| {
                outputs[key]
                    .as_ref()
                    .ok_or_else(|| format!("edge {edge}: unknown {key}"))
            };
            if can_send && known(&self.src.ready)?.is_one() {
                offer_at.get_or_insert(edge);
                if !ready {
                    held += 1;
                }
                pending |= data << ((sent % group) * s.from.width);
                sent += 1;
                if sent % group == 0 {
                    for _ in 0..part {
                        expected.push_back(&pending & &output_mask);
                        pending >>= s.to.width;
                    }
                }
            }
            if known(&self.dst.valid)?.is_one() {
                let got = known(&self.dst.data)?;
                let want = expected
                    .front()
                    .ok_or_else(|| format!("edge {edge}: unexpected delivery"))?;
                if got != want {
                    return Err(format!(
                        "edge {edge}: expected {}={want}, got {got}",
                        self.dst.data
                    ));
                }
                if ready {
                    first.get_or_insert(edge);
                    expected.pop_front();
                    stalled = false;
                    delivered += 1;
                } else {
                    stalled = true;
                }
            } else if stalled {
                return Err(format!(
                    "edge {edge}: {} dropped while stalled",
                    self.dst.valid
                ));
            }
            if sent == sent_goal && delivered == delivered_goal {
                // Check one more receiving edge for duplicated output.
                pins.get_mut(&self.src.valid).unwrap().set_zero();
                let drain = rise(&mut sim, &mut pins, s)?;
                if drain[&self.dst.valid] != Some(BigUint::ZERO) {
                    return Err(format!(
                        "edge {}: expected empty output after drain",
                        edge + 1
                    ));
                }
                return Ok(Transfers {
                    first: first.unwrap() - offer_at.unwrap(),
                    held,
                    sent,
                    delivered,
                });
            }
        }
        if sent < goal {
            Err(format!(
                "expected capacity >= {goal}, accepted {sent} under backpressure in {limit} edges"
            ))
        } else {
            Err(format!("expected {sent_goal} accepted and {delivered_goal} delivered in {limit} edges; got {sent} and {delivered}"))
        }
    }
}
