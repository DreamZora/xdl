//! Audit every routed register-to-register path in integer picoseconds.
//! Optional source tables retain sub-ps fractions lost in nextpnr's SDF.
use super::*;
use graph::Boundary;

type Arcs = BTreeMap<(String, String), i64>;

fn triple(raw: &str) -> Result<i64, String> {
    let t = raw
        .split(':')
        .map(str::parse::<i64>)
        .collect::<Result<Vec<_>, _>>()
        .map_err(|_| format!("bad SDF triple {raw}"))?;
    match t.as_slice() {
        [a, b, c] if 0 <= *a && a <= b && b <= c && *c <= i64::from(u32::MAX) => Ok(*c),
        _ => Err(format!("invalid SDF delay {raw}")),
    }
}

fn insert(map: &mut Arcs, a: &str, b: &str, t: i64) -> Result<(), String> {
    if map.insert((a.into(), b.into()), t).is_some() {
        return Err(format!("duplicate arc {a} -> {b}"));
    }
    Ok(())
}

#[derive(Default)]
struct Sdf {
    nets: Arcs,
    logic: Arcs,
    clock_q: BTreeMap<String, i64>,
    setup: Arcs,
}

fn arc(arcs: &Arcs, a: &str, b: &str) -> Result<i64, String> {
    arcs.get(&(a.into(), b.into()))
        .copied()
        .ok_or_else(|| format!("missing arc {a} -> {b}"))
}

impl Sdf {
    fn read(work: &Path, p: &Profile, g: &Boundary) -> Result<Self, String> {
        let raw = fs::read_to_string(work.join("timing.sdf"))
            .map_err(|e| e.to_string())?
            .replace('\\', "");
        let mut sdf = Self::default();
        let mut unit = false;
        let mut instance = "";
        let r = &p.packed_register;
        for line in raw.lines() {
            let tokens = line
                .split([' ', '\t', '(', ')'])
                .filter(|t| !t.is_empty())
                .collect::<Vec<_>>();
            match tokens.as_slice() {
                ["TIMESCALE", "1ps"] if !unit => unit = true,
                ["INSTANCE", name] => instance = name,
                ["INSTANCE"] => instance = "",
                ["INTERCONNECT", src, dst, rise, fall] => {
                    insert(&mut sdf.nets, src, dst, triple(rise)?.max(triple(fall)?))?
                }
                ["IOPATH", a, b, rise, fall] => {
                    let t = triple(rise)?.max(triple(fall)?);
                    if instance == g.name {
                        insert(&mut sdf.logic, a, b, t)?;
                    } else if *a == r.clock
                        && *b == r.output
                        && sdf.clock_q.insert(instance.into(), t).is_some()
                    {
                        return Err(format!("duplicate launch {instance}"));
                    }
                }
                ["SETUPHOLD", edge, pin, "posedge", clock, setup, _] => {
                    if *pin == r.input && *clock == r.clock {
                        insert(&mut sdf.setup, instance, edge, triple(setup)?)?;
                    }
                }
                ["TIMESCALE" | "INTERCONNECT" | "IOPATH" | "SETUPHOLD", ..] => {
                    return Err(format!("unsupported SDF entry {line}"))
                }
                _ => (),
            }
        }
        if !unit {
            return Err("missing SDF timescale 1ps".into());
        }
        Ok(sdf)
    }
}

// Pin spellings in a timing table use bus notation; the packed separator
// comes from the package. Only rows terminating on consumed output bits count.
fn library(
    text: &str,
    p: &Profile,
    g: &Boundary,
) -> Result<BTreeMap<(String, String), f64>, String> {
    let name = format!("CELL {}\n", g.block);
    let section = text
        .split_once(&name)
        .ok_or_else(|| format!("missing timing cell {}", g.block))?
        .1;
    let mut data = BTreeMap::new();
    let pin = |s: &str| s.trim_end_matches(']').replace('[', &p.separator);
    for line in section.lines().take_while(|l| !l.starts_with("CELL ")) {
        let columns = line.split_whitespace().collect::<Vec<_>>();
        let ["IOPATH", from, to, rise, fall] = columns.as_slice() else {
            continue;
        };
        let source = pin(from);
        if !g.sources.contains_key(&source) || !to.starts_with(&format!("{}[", p.output)) {
            continue;
        }
        let slow = |s: &str| {
            s.rsplit(':')
                .next()
                .and_then(|n| n.parse::<f64>().ok())
                .filter(|n| n.is_finite() && *n > 0.0 && *n < f64::from(u32::MAX))
                .ok_or_else(|| format!("invalid delay {s}"))
        };
        let t = slow(rise)?.max(slow(fall)?);
        if data.insert((source, pin(to)), t).is_some() {
            return Err(format!("duplicate table arc {from} -> {to}"));
        }
    }
    Ok(data)
}

fn verify_report(
    report: &Value,
    arrivals: &BTreeMap<String, i64>,
    p: &Profile,
    period: u32,
    worst: i64,
    paths: &[Value],
) -> Result<(), String> {
    let clocks = report["fmax"]
        .as_object()
        .filter(|o| o.len() == 1)
        .ok_or("expected one timed clock")?;
    let (clock, info) = clocks.iter().next().unwrap();
    let event = format!("posedge {clock}");
    let expected = 1e6 / f64::from(period);
    if !info["constraint"]
        .as_f64()
        .is_some_and(|v| (v / expected - 1.0).abs() < 1e-6)
        || !info["achieved"]
            .as_f64()
            .is_some_and(|v| (1e6 / v - worst as f64).abs() < 1.0)
    {
        return Err("reported clock or critical delay mismatch".into());
    }
    let mut critical = report["critical_paths"]
        .as_array()
        .ok_or("missing critical paths")?
        .iter()
        .filter(|path| path["from"] == event && path["to"] == event);
    let path = critical
        .next()
        .and_then(|row| row["path"].as_array())
        .ok_or("missing clocked data path")?;
    let delays = path
        .iter()
        .map(|stage| stage["delay"].as_f64().map(|d| (d * 1000.0).round() as i64))
        .collect::<Option<Vec<_>>>()
        .ok_or("missing critical delay")?;
    if critical.next().is_some()
        || delays.len() != 5
        || !paths.iter().any(|row| {
            row["truncated_ps"] == worst
                && row["launch"] == path[0]["from"]["cell"]
                && row["capture"] == path[4]["to"]["cell"]
                && row["pin"] == path[2]["from"]["port"]
                && path[2]["to"]["port"] == format!("{}{}{}", p.output, p.separator, row["output"])
                && row["clock_q"] == delays[0]
                && row["into_dsp"] == delays[1]
                && row["from_dsp"] == delays[3]
                && row["setup"] == delays[4]
                && delays.iter().try_fold(0i64, |acc, &v| acc.checked_add(v)) == Some(worst)
        })
    {
        return Err("critical path disagrees with pin delays or register endpoints".into());
    }
    let mut seen = BTreeMap::new();
    for net in report["detailed_net_timings"]
        .as_array()
        .ok_or("missing endpoint timings")?
    {
        if net["event"] != event {
            continue;
        }
        for e in net["endpoints"].as_array().ok_or("missing endpoints")? {
            if e["event"] != event {
                continue;
            }
            let name = e["cell"]
                .as_str()
                .ok_or("missing endpoint cell")?
                .to_owned();
            let value = (e["delay"][1].as_f64().ok_or("missing arrival")? * 1000.0).round() as i64;
            if e["port"] != p.packed_register.input || seen.insert(name, value).is_some() {
                return Err("duplicate or invalid endpoint".into());
            }
        }
    }
    if &seen != arrivals {
        let pin = arrivals
            .keys()
            .chain(seen.keys())
            .find(|pin| arrivals.get(*pin) != seen.get(*pin))
            .unwrap();
        return Err(format!(
            "endpoint {pin}: expected {:?} ps, found {:?} ps",
            arrivals.get(pin),
            seen.get(pin)
        ));
    }
    Ok(())
}

pub(super) fn audit(
    work: &Path,
    p: &Profile,
    g: &Boundary,
    report: &Value,
    table: Option<&str>,
    period: u32,
) -> Result<Value, String> {
    let sdf = Sdf::read(work, p, g)?;
    let db = table.map(|s| library(s, p, g)).transpose()?;
    let r = &p.packed_register;
    let clk = format!("{}/{}", g.clock, p.io.buffer_out);
    let clocks = g
        .sources
        .values()
        .chain(&g.sinks)
        .map(|n| arc(&sdf.nets, &clk, &format!("{n}/{}", r.clock)))
        .collect::<Result<BTreeSet<_>, _>>()?;
    if clocks.len() != 1 {
        return Err("nonuniform clock insertion".into());
    }
    let common_clock = *clocks.first().unwrap();
    let mut paths = Vec::new();
    let mut per_output = vec![0; p.result_width];
    let mut arrivals = BTreeMap::new();
    let mut worst = 0;
    for (pin, launch) in &g.sources {
        let first_output = p
            .inputs
            .iter()
            .zip(&p.first_outputs)
            .find_map(|(bus, outputs)| {
                pin.strip_prefix(&format!("{bus}{}", p.separator))?
                    .parse::<usize>()
                    .ok()
                    .and_then(|bit| outputs.get(bit))
            })
            .ok_or_else(|| format!("unknown source pin {pin}"))?;
        let cq = *sdf
            .clock_q
            .get(launch)
            .ok_or_else(|| format!("missing launch {launch}"))?;
        let first = arc(
            &sdf.nets,
            &format!("{launch}/{}", r.output),
            &format!("{}/{pin}", g.name),
        )?;
        for (bit, capture) in g.sinks.iter().enumerate() {
            let output = format!("{}{}{bit}", p.output, p.separator);
            let key = (pin.clone(), output.clone());
            let raw = sdf.logic.get(&key).copied();
            let delay = if let Some(data) = &db {
                let library = data.get(&key).copied();
                if !sdf.logic.is_empty() && raw != library.map(|v| v as i64) {
                    return Err(format!("timing arc mismatch {pin} -> {output}"));
                }
                library
            } else {
                raw.map(|v| v as f64)
            };
            if delay.is_some() != (bit >= *first_output) {
                return Err(format!(
                    "missing or unexpected timing arc: {pin} -> {output}"
                ));
            }
            let Some(delay) = delay else { continue };
            if delay <= 0.0 {
                return Err(format!("invalid delay {pin} -> {output}"));
            }
            let second = arc(
                &sdf.nets,
                &format!("{}/{output}", g.name),
                &format!("{capture}/{}", r.input),
            )?;
            let setup =
                arc(&sdf.setup, capture, "posedge")?.max(arc(&sdf.setup, capture, "negedge")?);
            let fixed = cq + first + second + setup;
            let total = fixed + delay.ceil() as i64;
            let truncated = fixed + delay as i64;
            worst = worst.max(truncated);
            per_output[bit] = per_output[bit].max(total);
            let arrival = arrivals.entry(capture.clone()).or_insert(0);
            *arrival = (*arrival).max(common_clock + truncated - setup);
            paths.push(json!({"pin":pin,"output":bit,"launch":launch,"capture":capture,
                "clock_q":cq,"into_dsp":first,"logic":delay.to_string(),"from_dsp":second,"setup":setup,
                "total_ps":total,"truncated_ps":truncated}));
        }
    }
    if paths.len() != g.count || arrivals.len() != p.result_width {
        return Err(format!(
            "expected {} paths to {} outputs, observed {} paths to {}",
            g.count,
            p.result_width,
            paths.len(),
            arrivals.len()
        ));
    }
    if !sdf.logic.is_empty() {
        verify_report(report, &arrivals, p, period, worst, &paths)?;
    } else if !report["fmax"].as_object().is_some_and(|f| f.is_empty()) {
        return Err("router frequency without combinational SDF evidence".into());
    }
    let delay = per_output.iter().max().unwrap();
    let slack = i64::from(period) - delay;
    let critical = paths
        .iter()
        .find(|path| path["total_ps"] == *delay)
        .ok_or("no critical path")?;
    put(
        &work.join("paths.json"),
        serde_json::to_vec_pretty(&paths).map_err(|e| e.to_string())?,
    )?;
    Ok(
        json!({"cell":g.name,"block":g.block,"source_registers":g.sources.values().collect::<BTreeSet<_>>().len(),
        "output_registers":g.sinks.len(),"pin_pairs":paths.len(),"common_clock_ps":clocks.first(),
        "per_output_ps":per_output,"critical":critical,"period_ps":period,"slack_ps":slack,
        "native_fmax":report["fmax"],"database":db.map(|_|&p.timing_sha256),
        "status":if slack>=0{"met"}else{"violated"}}),
    )
}
