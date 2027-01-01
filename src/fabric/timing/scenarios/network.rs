//! Physical clock resources. Device rules identify the switches and their
//! built-in feedback taps; the board supplies references and control history.
//! No configuration choice is made or modified during this check.
use super::model::{Bindings, ClockPlan};
use super::{is_clock, Device, Layout, TimingIr, Wiring};
use num_bigint::BigInt;
use num_rational::BigRational as Ratio;
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};

#[derive(Clone, Debug, Default, Deserialize, Serialize)]
#[serde(default, deny_unknown_fields)]
pub(super) struct Network {
    banks: BTreeMap<String, String>,
    tracks: BTreeMap<String, Track>,
    controllers: BTreeMap<String, Controller>,
}

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(rename_all = "snake_case")]
enum Scope {
    Global,
    Regional,
    Local,
    Dedicated,
}

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Track {
    scope: Scope,
    capacity: usize,
    switches: Vec<String>,
    #[serde(default)]
    regions: Vec<String>,
    #[serde(default)]
    banks: Vec<String>,
    #[serde(default)]
    sinks: Vec<String>,
}

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Controller {
    sources: Vec<String>,
    outputs: BTreeMap<String, Output>,
    dynamic: bool,
    same_bank: bool,
    gated: bool,
    min_reset_ps: u64,
    pll: Option<Pll>,
}

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Output {
    divide: u32,
    /// Nominal rising/falling offsets as fractions of a logical period.
    rise: [u32; 2],
    fall: [u32; 2],
}

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(rename_all = "snake_case")]
enum Loss {
    Retain,
    Clear,
}

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(rename_all = "snake_case")]
enum Feedback {
    Internal,
    /// Dedicated feedback connected to a specific output switch.
    Tap(String),
}

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Pll {
    input_divide: u32,
    multiply: u32,
    input_range: [u32; 2],
    multiply_range: [u32; 2],
    divide_range: [u32; 2],
    reference_hz: [u64; 2],
    pfd_hz: [u64; 2],
    vco_hz: [u64; 2],
    output_hz: [u64; 2],
    feedback: Feedback,
    loss: Loss,
}

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Event {
    at_ps: u64,
    source: String,
    present: bool,
    enable: bool,
    reset: bool,
    /// An observation of lock acquisition, not a predicted settling time.
    acquired: bool,
    expect_locked: Option<bool>,
    expect_valid: bool,
}

fn ratio([a, b]: [u32; 2]) -> Ratio {
    Ratio::new(BigInt::from(a), BigInt::from(b))
}

impl Controller {
    fn validate(&self, id: &str) -> Result<(), String> {
        if self.sources.is_empty() || self.outputs.is_empty() {
            return Err(format!("{id}: clock controller needs sources and outputs"));
        }
        if let Some(pll) = &self.pll {
            for (v, [a, b]) in [
                (pll.input_divide, pll.input_range),
                (pll.multiply, pll.multiply_range),
            ] {
                if a == 0 || !(a..=b).contains(&v) {
                    return Err(format!("{id}: invalid PLL multiplier or input divider {v}"));
                }
            }
            for [min, max] in [pll.reference_hz, pll.pfd_hz, pll.vco_hz, pll.output_hz] {
                if min == 0 || min > max {
                    return Err(format!("{id}: invalid frequency range {min}..{max} Hz"));
                }
            }
            if let Feedback::Tap(switch) = &pll.feedback {
                if !self.outputs.contains_key(switch) {
                    return Err(format!("{id}: unknown feedback tap {switch}"));
                }
            }
        }
        let [min, max] = self.pll.as_ref().map_or([1, 1], |p| p.divide_range);
        for (switch, output) in &self.outputs {
            if min == 0
                || !(min..=max).contains(&output.divide)
                || output.rise[1] == 0
                || output.fall[0] >= output.fall[1]
                || ratio(output.rise) >= ratio(output.fall)
            {
                return Err(format!("{id}: invalid divider or waveform at {switch}"));
            }
        }
        Ok(())
    }

    fn frequencies(
        &self,
        source: u64,
        outputs: &BTreeMap<&str, &str>,
        ir: &TimingIr,
    ) -> Result<Value, String> {
        let mut carrier = Ratio::from_integer(BigInt::from(source));
        let mut result = json!({"reference_hz":source,"outputs":{}});
        let check = |field: &str, value: &Ratio, [min, max]: [u64; 2]| {
            if value < &Ratio::from_integer(BigInt::from(min))
                || value > &Ratio::from_integer(BigInt::from(max))
            {
                Err(format!("{field} {value} Hz outside {min}..{max} Hz"))
            } else {
                Ok(())
            }
        };
        if let Some(pll) = &self.pll {
            check("reference", &carrier, pll.reference_hz)?;
            carrier /= BigInt::from(pll.input_divide);
            check("PFD", &carrier, pll.pfd_hz)?;
            result["pfd_hz"] = json!(carrier.to_string());
            carrier *= BigInt::from(pll.multiply);
            check("VCO", &carrier, pll.vco_hz)?;
            result["vco_hz"] = json!(carrier.to_string());
            if let Feedback::Tap(switch) = &pll.feedback {
                if !outputs.contains_key(switch.as_str()) {
                    return Err(format!("feedback tap {switch} is not on an active branch"));
                }
            }
            result["feedback"] = json!(pll.feedback);
        }
        for (&switch, &clock) in outputs {
            let spec = &self.outputs[switch];
            let actual = &carrier / BigInt::from(spec.divide);
            if let Some(pll) = &self.pll {
                check("output", &actual, pll.output_hz)?;
            }
            let wave = &ir
                .clocks
                .get(clock)
                .ok_or_else(|| format!("missing clock constraint for {clock}"))?
                .waveform;
            if &actual != wave.period.frequency().hertz() {
                return Err(format!(
                    "output {switch} supplies {actual} Hz instead of {} Hz for {clock}",
                    wave.period.frequency().hertz()
                ));
            }
            if ratio(spec.rise) * wave.period.seconds() != wave.rise
                || ratio(spec.fall) * wave.period.seconds() != wave.fall
            {
                return Err(format!(
                    "output {switch} does not supply the waveform of {clock}"
                ));
            }
            result["outputs"][switch] = json!({"clock":clock,"hz":actual.to_string(),"divide":spec.divide,
                "rise":spec.rise,"fall":spec.fall});
        }
        Ok(result)
    }

    fn replay(
        &self,
        initial: &str,
        events: &[Event],
        banks: &BTreeMap<String, String>,
    ) -> Result<Vec<Value>, String> {
        let mut selected = initial;
        let mut reset = None;
        let mut previous = None;
        let mut locked = false;
        let mut valid = false;
        let mut log = Vec::new();
        for event in events {
            let t = event.at_ps;
            if previous.is_some_and(|p| t <= p) {
                return Err(format!("{t} ps: non-increasing controller event"));
            }
            if !event.enable && !self.gated {
                return Err(format!("{t} ps: gate unavailable"));
            }
            if event.source != selected {
                if !self.dynamic || !self.sources.contains(&event.source) {
                    return Err(format!("{t} ps: cannot switch to {}", event.source));
                }
                if self.same_bank && banks[selected] != banks[&event.source] {
                    return Err(format!("{t} ps: clock switch crosses bank"));
                }
                if self.min_reset_ps > 0 && (reset.is_none() || !event.reset) {
                    return Err(format!("{t} ps: source change outside reset"));
                }
                selected = &event.source;
                valid = false;
                locked = false;
            }
            if event.reset {
                reset.get_or_insert(t);
                locked = false;
                valid = false;
            } else {
                if let Some(start) = reset.take() {
                    if t - start < self.min_reset_ps || !event.present {
                        return Err(format!("{t} ps: reset too short or reference unstable"));
                    }
                }
                if !event.present {
                    valid = false;
                    if self
                        .pll
                        .as_ref()
                        .is_some_and(|p| matches!(p.loss, Loss::Clear))
                    {
                        locked = false;
                    }
                }
            }
            if event.acquired {
                if self.pll.is_none() || event.reset || !event.present {
                    return Err(format!("{t} ps: impossible lock acquisition"));
                }
                valid = true;
                locked = true;
            }
            if self.pll.is_none() {
                valid = event.present && !event.reset;
            }
            let active = valid && event.enable;
            let status = self.pll.as_ref().map(|_| locked);
            if status != event.expect_locked || active != event.expect_valid {
                return Err(format!("{t} ps: observed locked={status:?}, valid={active}, expected locked={:?}, valid={}",event.expect_locked,event.expect_valid));
            }
            log.push(json!({"at_ps":t,"source":selected,"locked":status,"valid":active}));
            previous = Some(t);
        }
        Ok(log)
    }
}

impl Network {
    pub(super) fn validate(
        &self,
        device: &Device,
        bindings: &Bindings,
        switches: &BTreeSet<&str>,
    ) -> Result<(), String> {
        let eligible: BTreeSet<_> = device
            .sites
            .iter()
            .filter(|site| site.kind == "clock")
            .filter_map(|s| s.pad.as_ref())
            .collect();
        for (pad, bank) in &self.banks {
            if !eligible.contains(pad) || bank.trim().is_empty() {
                return Err(format!("invalid clock source {pad} or bank {bank}"));
            }
        }
        for (name, track) in &self.tracks {
            if track.capacity == 0
                || track.switches.is_empty()
                || track
                    .switches
                    .iter()
                    .any(|s| !switches.contains(s.as_str()))
                || track
                    .banks
                    .iter()
                    .any(|b| !self.banks.values().any(|v| v == b))
                || track.sinks.iter().any(|m| !bindings.modes.contains_key(m))
                || track.regions.iter().any(|r| !bindings.regions.contains(r))
            {
                return Err(format!("{name}: invalid clock track, scope or capacity"));
            }
        }
        let mut outputs = BTreeSet::new();
        for (name, control) in &self.controllers {
            control.validate(name)?;
            if control
                .sources
                .iter()
                .any(|pad| !self.banks.contains_key(pad))
            {
                return Err(format!("{name}: missing clock source bank"));
            }
            for switch in control.outputs.keys() {
                if !switches.contains(switch.as_str()) || !outputs.insert(switch) {
                    return Err(format!(
                        "{name}: unknown or ambiguous clock output {switch}"
                    ));
                }
            }
        }
        Ok(())
    }
}

pub(super) struct Routes<'a> {
    pub bindings: &'a Bindings,
    pub wiring: &'a Wiring<'a>,
    pub paths: &'a [Vec<(&'a str, bool)>],
    pub device: &'a Device,
    pub layout: &'a Layout,
    pub ir: &'a TimingIr,
}

impl Network {
    pub(super) fn analyze(&self, inputs: Routes<'_>, plan: &ClockPlan) -> Result<Value, String> {
        let mut occupancy = BTreeMap::<_, BTreeSet<_>>::new();
        let mut controllers = BTreeMap::<_, BTreeMap<_, _>>::new();
        let mut primary = BTreeMap::new();
        let mut uses = BTreeMap::new();
        for (route, path) in inputs.wiring.routes.iter().zip(inputs.paths) {
            let site = &inputs.bindings.sites[inputs.layout.sites[route.to]];
            let pad = inputs.device.sites[inputs.layout.sites[route.from]]
                .pad
                .as_deref();
            let mut control = None;
            for &(switch, _) in path {
                for (name, track) in &self.tracks {
                    if !track.switches.iter().any(|s| s == switch) {
                        continue;
                    }
                    if !is_clock(route.to_pin) {
                        return Err(format!("{name}: clock track used for data"));
                    }
                    if !track.regions.is_empty()
                        && !site
                            .region
                            .as_ref()
                            .is_some_and(|r| track.regions.contains(r))
                    {
                        return Err(format!(
                            "{name}: unreachable clock region {:?}",
                            site.region
                        ));
                    }
                    if !track.sinks.is_empty() && !track.sinks.contains(&site.mode) {
                        return Err(format!("{name}: clock cannot feed mode {}", site.mode));
                    }
                    if !track.banks.is_empty()
                        && !pad
                            .and_then(|p| self.banks.get(p))
                            .is_some_and(|b| track.banks.contains(b))
                    {
                        return Err(format!("{name}: clock source in wrong bank"));
                    }
                    let nets = occupancy.entry(name).or_default();
                    nets.insert(route.net);
                    if nets.len() > track.capacity {
                        return Err(format!(
                            "{name}: clock track capacity {} exceeded",
                            track.capacity
                        ));
                    }
                }
                for (name, controller) in &self.controllers {
                    if !controller.outputs.contains_key(switch) {
                        continue;
                    }
                    if !is_clock(route.to_pin) || control.replace(name).is_some() {
                        return Err(format!("{name}: cascaded or non-clock use of controller"));
                    }
                    let source = pad.ok_or("clock controller needs a source pad")?;
                    if !controller.sources.iter().any(|p| p == source) {
                        return Err(format!("{name}: unreachable source pad {source}"));
                    }
                    if primary
                        .insert(name, source)
                        .is_some_and(|prev| prev != source)
                    {
                        return Err(format!("{name}: conflicting reference sources"));
                    }
                    controllers
                        .entry(name)
                        .or_default()
                        .insert(switch, inputs.wiring.clocks[&route.net]);
                }
            }
            if is_clock(route.to_pin)
                && uses
                    .insert(route.net, control)
                    .is_some_and(|prev| prev != control)
            {
                return Err(format!(
                    "clock net {} mixes different generators",
                    route.net
                ));
            }
        }
        let mut result = json!({"tracks":{},"controllers":{}});
        for (name, nets) in occupancy {
            let track = &self.tracks[name];
            result["tracks"][name] =
                json!({"scope":track.scope,"nets":nets,"capacity":track.capacity});
        }
        if plan
            .events
            .keys()
            .any(|name| !controllers.contains_key(name))
        {
            return Err("control history supplied for an unused clock controller".into());
        }
        let mut references = BTreeSet::new();
        for (name, outputs) in controllers {
            let c = &self.controllers[name];
            let pad = primary[name];
            let events = plan.events.get(name).map(Vec::as_slice).unwrap_or_default();
            let log = c
                .replay(pad, events, &self.banks)
                .map_err(|e| format!("{name}: {e}"))?;
            let mut sources = BTreeMap::new();
            for reference in std::iter::once(pad).chain(events.iter().map(|e| e.source.as_str())) {
                if sources.contains_key(reference) {
                    continue;
                }
                let hz = *plan
                    .references_hz
                    .get(reference)
                    .ok_or_else(|| format!("{name}: missing reference frequency at {reference}"))?;
                if hz == 0 {
                    return Err(format!("{name}: zero reference frequency"));
                }
                if reference != pad
                    && inputs
                        .layout
                        .sites
                        .iter()
                        .any(|&id| inputs.device.sites[id].pad.as_deref() == Some(reference))
                {
                    return Err(format!(
                        "{name}: alternate reference {reference} already occupied"
                    ));
                }
                references.insert(reference);
                sources.insert(
                    reference,
                    c.frequencies(hz, &outputs, inputs.ir)
                        .map_err(|e| format!("{name}: {e}"))?,
                );
            }
            result["controllers"][name] =
                json!({"initial_source":pad,"sources":sources,"events":log});
        }
        if plan
            .references_hz
            .keys()
            .any(|pad| !references.contains(pad.as_str()))
        {
            return Err("reference frequency supplied for an unused clock source".into());
        }
        Ok(result)
    }
}
