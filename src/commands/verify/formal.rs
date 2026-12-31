//! The shared two-state subset and the Yosys SAT witness protocol.
use num_bigint::BigUint;
use serde_json::Value;
use std::collections::BTreeMap;
use std::fs;
use std::io;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::time::{Duration, Instant};
use xumi::ir::{Edge, ResetMode, Role, Type};
use xumi::project::Build;
use xumi::sim::Values;

#[derive(Clone, Debug)]
pub(crate) struct Interface {
    pub name: String,
    pub inputs: BTreeMap<String, usize>,
    pub outputs: BTreeMap<String, usize>,
    pub clock: Option<String>,
    pub reset: Option<String>,
}

impl Interface {
    pub(crate) fn new(build: &Build) -> Result<Self, String> {
        for unit in build.definitions.values() {
            let d = &unit.design;
            if d.latch.is_some() || !d.memories.is_empty() || d.domains.len() > 1 {
                return Err(format!(
                    "E_VERIFY: {}: latches, memories and multiple domains are unsupported",
                    d.module
                ));
            }
            for dom in d.domains.values() {
                if dom.edge != Edge::Rising
                    || dom.mode != ResetMode::Sync
                    || !dom.active_high
                    || dom.reset.is_none()
                {
                    return Err(format!(
                        "E_VERIFY: {}: require rising clock, active-high synchronous reset",
                        d.module
                    ));
                }
            }
            for signal in &d.signals {
                if matches!(
                    signal.role,
                    Role::Reg { reset: None, .. } | Role::SyncLevel { .. } | Role::Released
                ) || (signal.ty == Type::Clock
                    && !d.domains.values().any(|dom| dom.clock == signal.name))
                {
                    return Err(format!(
                        "E_VERIFY: {}.{}: require one clock and resettable state",
                        d.module, signal.name
                    ));
                }
            }
        }
        let d = &build.root().design;
        let domain = d.domains.values().next();
        let mut top = Self {
            name: build.top.clone(),
            inputs: BTreeMap::new(),
            outputs: BTreeMap::new(),
            clock: domain.map(|d| d.clock.clone()),
            reset: domain.and_then(|d| d.reset.clone()),
        };
        for signal in &d.signals {
            let pins = match signal.role {
                Role::Input => &mut top.inputs,
                Role::Output { .. } => &mut top.outputs,
                _ => continue,
            };
            pins.insert(signal.name.clone(), signal.ty.width());
        }
        for name in top
            .inputs
            .keys()
            .chain(top.outputs.keys())
            .chain([&top.name])
        {
            if name.is_empty()
                || name.starts_with("xumi_")
                || !name.bytes().enumerate().all(|(i, c)| {
                    c == b'_' || c.is_ascii_alphabetic() || (i != 0 && c.is_ascii_digit())
                })
            {
                return Err(format!("E_VERIFY: unsupported identifier {name:?}"));
            }
        }
        if top.inputs.is_empty()
            || top.outputs.is_empty()
            || matches!(top.name.as_str(), "Reference" | "Monitor" | "XumiCheck")
        {
            return Err("E_VERIFY: need a distinct Xumi module with inputs and outputs".into());
        }
        Ok(top)
    }
}

pub(crate) fn read(target: &str) -> Result<&'static str, String> {
    match target {
        "sv" => Ok("read_verilog -sv"),
        "v" => Ok("read_verilog"),
        "rtlil" | "gates" => Ok("read_rtlil"),
        _ => Err(format!(
            "E_VERIFY: expected sv, v, rtlil or gates, got {target}"
        )),
    }
}

// Reject extra constraints and state the implicit-edge replay cannot honor.
// In particular, SAT does not model clock levels; the clock cannot be data.
pub(crate) fn validate_flat(top: &Interface, flat: &Value) -> Result<(), String> {
    let module = &flat["modules"]["XumiCheck"];
    let clock = top.clock.as_ref().map(|pin| &module["ports"][pin]["bits"]);
    if clock.is_some_and(|bits| {
        bits.as_array()
            .is_none_or(|v| v.len() != 1 || !v[0].is_number())
    }) {
        return Err("E_VERIFY: missing or invalid clock pin".into());
    }
    let check_bits = |bits: &Value, clock_pin: bool| {
        for bit in bits.as_array().ok_or("E_VERIFY: malformed net")? {
            if !clock_pin && clock.is_some_and(|clk| &clk[0] == bit) {
                return Err("E_VERIFY: clock used as data".to_string());
            }
            if bit == "x" || bit == "z" {
                return Err("E_VERIFY: undefined bit in two-state model".to_string());
            }
        }
        Ok(())
    };
    // Constants or clock aliases on outputs need not occur on a cell.
    for port in module["ports"]
        .as_object()
        .ok_or("E_VERIFY: missing ports")?
        .values()
    {
        if port["direction"] == "output" {
            check_bits(&port["bits"], false)?;
        }
    }
    let cells = module["cells"]
        .as_object()
        .ok_or("E_VERIFY: missing flattened cells")?;
    for cell in cells.values() {
        let kind = cell["type"].as_str().ok_or("E_VERIFY: missing cell type")?;
        let lower = kind.to_ascii_lowercase();
        if !kind.starts_with('$')
            || [
                "latch",
                "mem",
                "assume",
                "any",
                "allconst",
                "allseq",
                "tribuf",
                "shiftx",
                "initstate",
                "check",
                "cover",
                "assert",
            ]
            .iter()
            .any(|k| lower.contains(k))
        {
            return Err(format!("E_VERIFY: unsupported cell {kind}"));
        }
        let pin = match kind {
            "$dff" | "$sdff" | "$dffe" | "$sdffe"
                if cell["parameters"]["CLK_POLARITY"]
                    .as_str()
                    .is_some_and(|s| s.trim_start_matches('0') == "1") =>
            {
                Some("CLK")
            }
            "$_DFF_P_" | "$_SDFF_PP0_" | "$_SDFF_PP1_" | "$_SDFF_PN0_" | "$_SDFF_PN1_" => Some("C"),
            _ if lower.contains("ff") => {
                return Err(format!("E_VERIFY: unsupported clock or cell {kind}"))
            }
            _ => None,
        };
        let connections = cell["connections"]
            .as_object()
            .ok_or("E_VERIFY: missing cell connections")?;
        if let Some(pin) = pin {
            if clock.is_none() || connections.get(pin) != clock {
                return Err(format!("E_VERIFY: unsupported clock for {kind}"));
            }
        }
        for (key, bits) in connections {
            check_bits(bits, Some(key.as_str()) == pin)?;
        }
    }
    Ok(())
}

pub(crate) fn proved(log: &str) -> Result<bool, String> {
    for line in log.lines() {
        if (line.starts_with("SAT ") || line.starts_with("Interrupted SAT solver:"))
            && line.to_ascii_lowercase().contains("timeout")
        {
            return Err("E_TIMEOUT: Yosys SAT timed out".into());
        }
    }
    let mut verdicts = log
        .lines()
        .filter_map(|line| line.strip_prefix("SAT proof finished - "));
    match (verdicts.next(), verdicts.next()) {
        (Some("no model found: SUCCESS!"), None) => Ok(true),
        (Some("model found: FAIL!"), None) => Ok(false),
        _ => Err("E_UNKNOWN: missing or ambiguous SAT verdict".into()),
    }
}

/// SAT prints binary pin values after the decimal and hexadecimal columns.
/// The initial register rows are not samples. Never interpret x as a zero.
pub(super) fn rows(
    log: &str,
    widths: &BTreeMap<String, usize>,
    step: usize,
    sequential: bool,
) -> Result<Vec<Values>, String> {
    let mut frames = vec![Values::new(); step];
    for line in log.lines() {
        let mut fields = line.split_ascii_whitespace();
        let index = if sequential {
            let Some(n) = fields.next().and_then(|n| n.parse::<usize>().ok()) else {
                continue;
            };
            n.checked_sub(1).ok_or("E_VERIFY: invalid witness time")?
        } else {
            0
        };
        let Some(name) = fields.next().and_then(|s| s.strip_prefix('\\')) else {
            continue;
        };
        let Some(width) = widths.get(name) else {
            continue;
        };
        let bits = fields.nth(2).ok_or("E_VERIFY: missing witness value")?;
        let value = BigUint::parse_bytes(bits.as_bytes(), 2)
            .filter(|_| bits.bytes().all(|c| matches!(c, b'0' | b'1')))
            .ok_or_else(|| format!("E_UNKNOWN: undefined witness value for {name}"))?;
        if fields.next().is_some()
            || bits.len() != *width
            || index >= step
            || frames[index].insert(name.to_owned(), value).is_some()
        {
            return Err(format!("E_VERIFY: invalid witness row: {line}"));
        }
    }
    if frames.iter().any(|f| f.len() != widths.len()) {
        return Err("E_VERIFY: incomplete SAT witness".into());
    }
    Ok(frames)
}

pub(crate) fn model(
    log: &str,
    top: &Interface,
    step: usize,
    marker: &str,
) -> Result<Option<Vec<Values>>, String> {
    if proved(log)? {
        return Ok(None);
    }
    let mut widths = top.inputs.clone();
    widths.insert(marker.to_string(), 1);
    let mut frames = rows(log, &widths, step, top.clock.is_some())?;
    if let Some(reset) = &top.reset {
        if frames.first().and_then(|f| f.get(reset)) != Some(&BigUint::from(1u8)) {
            return Err("E_VERIFY: missing initial reset in SAT witness".into());
        }
    }
    for (i, frame) in frames.iter_mut().enumerate() {
        if let Some(clock) = &top.clock {
            frame.remove(clock);
        }
        let hit = frame.remove(marker).unwrap().bit(0);
        if hit && (i > 0 || top.clock.is_none()) {
            frames.truncate(i + 1);
            return Ok(Some(frames));
        }
    }
    Err("E_VERIFY: no observed violation in SAT witness".into())
}

pub(crate) struct Work(PathBuf);

fn io_error(e: io::Error) -> String {
    format!("E_IO: {e}")
}

impl Work {
    pub(crate) fn new() -> Result<Self, String> {
        static NEXT: AtomicUsize = AtomicUsize::new(0);
        let mut dir = fs::DirBuilder::new();
        #[cfg(unix)]
        {
            use std::os::unix::fs::DirBuilderExt;
            dir.mode(0o700);
        }
        loop {
            let number = NEXT.fetch_add(1, Ordering::Relaxed);
            let path =
                std::env::temp_dir().join(format!("xumi-verify-{}-{number}", std::process::id()));
            match dir.create(&path) {
                Ok(()) => return Ok(Self(path)),
                Err(e) if e.kind() == io::ErrorKind::AlreadyExists => continue,
                Err(e) => return Err(io_error(e)),
            }
        }
    }
    pub(crate) fn write(&self, filename: &str, data: &str) -> Result<(), String> {
        fs::write(self.0.join(filename), data).map_err(io_error)
    }
    pub(crate) fn read(&self, filename: &str) -> Result<String, String> {
        fs::read_to_string(self.0.join(filename)).map_err(|e| format!("E_IO: {filename}: {e}"))
    }
    pub(crate) fn command(
        &self,
        tool: &str,
        args: &[&str],
        timeout: Duration,
    ) -> Result<String, String> {
        let path = Path::new(tool);
        let executable = if path.components().count() > 1 {
            std::path::absolute(path).map_err(io_error)?
        } else {
            path.to_owned()
        };
        let output = |name: &str| fs::File::create(self.0.join(name)).map_err(io_error);
        let mut child = Command::new(executable)
            .args(args)
            .current_dir(&self.0)
            .stdin(Stdio::null())
            .stdout(output("stdout")?)
            .stderr(output("stderr")?)
            .spawn()
            .map_err(|e| format!("E_TOOL: {tool}: {e}"))?;
        let start = Instant::now();
        let status = loop {
            if let Some(status) = child.try_wait().map_err(io_error)? {
                break status;
            }
            if start.elapsed() >= timeout {
                let _ = child.kill();
                let _ = child.wait();
                return Err(format!("E_TIMEOUT: {tool} exceeded {timeout:?}"));
            }
            std::thread::sleep(
                Duration::from_millis(5).min(timeout.saturating_sub(start.elapsed())),
            );
        };
        let stdout = self.read("stdout")?;
        if !status.success() {
            let stderr = self.read("stderr")?;
            let log = if stderr.is_empty() { &stdout } else { &stderr };
            let mut last: Vec<_> = log.lines().rev().take(8).collect();
            last.reverse();
            return Err(format!("E_TOOL: {tool} {status}: {}", last.join("\n")));
        }
        Ok(stdout)
    }
    pub(crate) fn run(&self, yosys: &str, script: &str, timeout: Duration) -> Result<(), String> {
        self.write("verify.ys", script)?;
        self.command(yosys, &["-Q", "-T", "-s", "verify.ys"], timeout)?;
        Ok(())
    }
}
impl Drop for Work {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

pub(crate) fn values(pins: &Values) -> Value {
    pins.iter()
        .map(|(name, n)| {
            let number = n.to_string().parse().expect("unsigned integer");
            (name.clone(), Value::Number(number))
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    const SAT: &str = "SAT proof finished - model found: FAIL!\n";
    const UNSAT: &str = "SAT proof finished - no model found: SUCCESS!\n";

    #[test]
    fn verdicts_must_be_unique_and_decisive() {
        assert_eq!(proved(SAT), Ok(false));
        assert_eq!(proved(UNSAT), Ok(true));
        for log in ["", "SAT proof finished - UNKNOWN", &format!("{SAT}{UNSAT}")] {
            assert!(proved(log).unwrap_err().starts_with("E_UNKNOWN:"));
        }
        for log in [
            "Interrupted SAT solver: TIMEOUT!",
            "SAT solving finished - timeout!",
        ] {
            assert!(proved(log).unwrap_err().starts_with("E_TIMEOUT:"));
        }
    }

    #[test]
    fn the_reset_edge_is_not_a_failure_or_a_replay_input_clock() {
        let top = Interface {
            name: "Test".into(),
            inputs: BTreeMap::from([("clk".into(), 1), ("reset".into(), 1)]),
            outputs: BTreeMap::from([("out".into(), 1)]),
            clock: Some("clk".into()),
            reset: Some("reset".into()),
        };
        let table="1 \\clk 0 0 0\n1 \\reset 1 1 1\n1 \\xumi_hit 1 1 1\n2 \\clk 0 0 0\n2 \\reset 0 0 0\n2 \\xumi_hit 1 1 1\n";
        let parse = |rows: &str| model(&format!("{SAT}{rows}"), &top, 2, "xumi_hit");
        let frames = parse(table).unwrap().unwrap();
        assert_eq!(frames.len(), 2);
        assert_eq!(values(&frames[0]), serde_json::json!({"reset":1}));
        for invalid in [
            table.repeat(2),
            table.replace("2 \\clk 0 0 0", ""),
            table.replace("1 \\reset 1 1 1", "1 \\reset 0 0 0"),
            table.replace("2 \\xumi_hit 1 1 1", "2 \\xumi_hit 0 0 0"),
            table.replace("2 \\reset 0 0 0", "2 \\reset 0 0 x"),
        ] {
            assert!(parse(&invalid).is_err(), "{invalid}");
        }
    }
}
