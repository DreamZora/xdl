//! Read actual constraints, endpoint inventories and min/max paths back from OpenSTA.
use super::*;
use mapping::Inventory;

pub(super) struct Analysis<'a> {
    pub work: &'a Path,
    pub intent: &'a Intent,
    pub inv: &'a Inventory,
    pub profile: &'a Profile,
}

fn normalized(s: &str) -> Vec<String> {
    let mut result = Vec::new();
    for line in s.replace("\\\n", " ").lines() {
        if !line.trim().is_empty() && !line.starts_with('#') {
            result.push(line.split_whitespace().collect::<Vec<_>>().join(" "));
        }
    }
    result.sort();
    result
}

fn inventory(header: &str, tag: &str, expected: impl IntoIterator<Item = String>) -> Result<()> {
    let key = format!("{tag} ");
    let mut actual: Vec<_> = header
        .lines()
        .filter_map(|s| s.strip_prefix(&key))
        .collect();
    let mut required: Vec<_> = expected.into_iter().collect();
    actual.sort();
    required.sort();
    ensure!(
        actual == required,
        "E_COVERAGE: {tag}: expected {required:?}, got {actual:?}"
    );
    Ok(())
}

impl Analysis<'_> {
    pub fn corner(&self, exe: &Path, name: &str, seed: &str) -> Result<Value> {
        let top = if self.intent.crossing {
            "XumiClockBoard"
        } else {
            &self.intent.top
        };
        let pairs = self
            .inv
            .pairs
            .iter()
            .map(|(a, b)| format!("{{{a}}} {{{b}}}"))
            .collect::<Vec<_>>()
            .join(" ");
        let body = format!(
            "set top {top}\nset crossing {}\nset pairs {{{pairs}}}\n{}",
            u8::from(self.intent.crossing),
            include_str!("check.tcl")
        );
        let token = digest(format!("{seed} {name} {body}"));
        let path = format!("{name}.tcl");
        fs::write(
            self.work.join(&path),
            format!("set identity {token}\n{body}"),
        )
        .map_err(io)?;
        let log = command(exe, self.work, &["-no_init", "-no_splash", "-exit", &path])?;
        fs::write(self.work.join(format!("{name}.log")), &log).map_err(io)?;
        for (digits, source, suffix) in [
            (6, "effective.sdc", "sdc"),
            (12, "precise.sdc", "precise.sdc"),
        ] {
            let path = self.work.join(source);
            let actual = normalized(&fs::read_to_string(&path).map_err(io)?);
            let expected = normalized(&self.intent.sdc(self.profile, Some(digits))?);
            if actual != expected {
                let first = actual
                    .iter()
                    .zip(&expected)
                    .position(|(a, b)| a != b)
                    .unwrap_or(actual.len().min(expected.len()));
                return Err(format!(
                    "E_SDC: {name}: {digits}-digit readback: expected {:?}, got {:?}",
                    expected.get(first),
                    actual.get(first)
                ));
            }
            fs::rename(path, self.work.join(format!("{name}.{suffix}"))).map_err(io)?;
        }
        self.parse(&log, name, &token)
    }

    fn parse(&self, log: &str, name: &str, token: &str) -> Result<Value> {
        let body = log
            .strip_prefix(&format!("BEGIN {token}\n"))
            .and_then(|s| s.strip_suffix(&format!("DONE {token}\n")))
            .ok_or_else(|| {
                format!(
                    "E_STALE_REPORT: {name}: wrong or truncated STA transcript: {}",
                    log.lines().next().unwrap_or("")
                )
            })?;
        let mut sections = body.split("\nCHECK ");
        let header = sections.next().ok_or("E_COVERAGE: missing inventory")?;
        let intent = self.intent;
        inventory(
            header,
            "LIB",
            [self.profile.device.models[name].library.clone()],
        )?;
        for (clock, c) in &intent.clocks {
            let rows: Vec<Vec<_>> = header
                .lines()
                .map(|s| s.split_whitespace().collect::<Vec<_>>())
                .filter(|r| r.first() == Some(&clock.as_str()))
                .collect();
            ensure!(
                rows.len() == 1
                    && rows[0].len() == 4 + usize::from(c.generated)
                    && (!c.generated || rows[0][4] == "(generated)")
                    && fs_value(rows[0][1])? == c.period
                    && fs_value(rows[0][2])? == c.rising
                    && fs_value(rows[0][3])? == c.falling,
                "E_CLOCK: {clock}: unexpected waveform {rows:?}"
            );
        }
        let mut constants = Vec::new();
        if !intent.crossing {
            inventory(header, "REG", self.inv.owners.keys().cloned())?;
            inventory(
                header,
                "RISE",
                self.inv
                    .owners
                    .iter()
                    .map(|(cell, clock)| format!("{clock} {cell}")),
            )?;
            inventory(
                header,
                "PORT",
                intent.clocks.keys().chain(intent.ports.keys()).cloned(),
            )?;
            constants = entries(&self.inv.endpoints["ports"])
                .filter(|(_, v)| v["status"] == "constant")
                .map(|(p, _)| p)
                .collect();
        }
        let warnings: Vec<_> = log
            .lines()
            .filter(|s| s.starts_with("Warning:") || s.starts_with("Error:"))
            .collect();
        if !constants.is_empty() {
            let count = constants.len();
            let expected = if count == 1 {
                "Warning: There is 1 unconstrained endpoint.".to_owned()
            } else {
                format!("Warning: There are {count} unconstrained endpoints.")
            };
            let mut pins: Vec<_> = header
                .lines()
                .skip_while(|s| *s != expected)
                .skip(1)
                .take(count)
                .map(str::trim)
                .collect();
            pins.sort();
            ensure!(
                warnings == [expected] && pins == constants,
                "E_COVERAGE: unconstrained endpoints {pins:?}, expected {constants:?}"
            );
        } else {
            ensure!(warnings.is_empty(), "E_STA: {warnings:?}");
        }
        let mut points = Vec::new();
        let mut waived = 0;
        let r = &self.profile.primitive;
        let prefix = if intent.crossing { "dut/" } else { "" };
        for (start, end) in &self.inv.pairs {
            let stage = intent.chains.iter().find_map(|chain| {
                (0..2)
                    .find(|i| {
                        *start == format!("{prefix}{}/{}", chain.cells[*i], r.output)
                            && *end == format!("{prefix}{}/{}", chain.cells[*i + 1], r.data)
                    })
                    .map(|i| (chain, i))
            });
            let skip = stage.is_some_and(|(chain, i)| i == 0 && chain.waived);
            let port = |pin: &str| -> Result<&str> {
                if let Some((cell, _)) = pin.split_once('/') {
                    self.inv.owners.get(cell).map(String::as_str)
                } else {
                    intent.ports.get(pin).map(|p| p.clock.as_str())
                }
                .ok_or_else(|| format!("E_CLOCK: {pin}"))
            };
            let (launch, capture, fall) = match stage {
                Some((c, i)) => (
                    c.clocks[i].as_str(),
                    c.clocks[i + 1].as_str(),
                    [c.edges[i] == "falling", c.edges[i + 1] == "falling"],
                ),
                None => (port(start)?, port(end)?, [false, false]),
            };
            for mode in ["min", "max"] {
                let key = format!("{start} {end} {mode}");
                let section = sections
                    .next()
                    .and_then(|s| s.split_once('\n'))
                    .ok_or_else(|| format!("E_COVERAGE: missing {key}"))?;
                let text = section.1.trim_end();
                ensure!(
                    section.0 == key && (text == "MISSING") == skip,
                    "E_COVERAGE: {key}: waived={skip}, got {}",
                    section.0
                );
                let mut point = if skip {
                    waived += 1;
                    json!({"status":"waived"})
                } else {
                    let request = PathCheck {
                        start,
                        end,
                        mode,
                        clocks: [launch, capture],
                        fall,
                    };
                    request
                        .read(intent, text)
                        .map_err(|e| format!("{e}: {key}"))?
                };
                point["start"] = json!(start);
                point["end"] = json!(end);
                point["mode"] = json!(mode);
                point["launch"] = json!(launch);
                point["capture"] = json!(capture);
                if let Some((chain, i)) = stage {
                    point["chain"] = json!(chain.key);
                    point["stage"] = json!(i + 1);
                }
                points.push(point);
            }
        }
        ensure!(
            sections.next().is_none(),
            "E_COVERAGE: unexpected extra STA path"
        );
        let failures = points.iter().filter(|p| p["status"] == "VIOLATED").count();
        let mut view = json!({"token":token,"expected":self.inv.pairs.len()*2,"observed":points.len()-waived,
            "waived":waived,"unconstrained":constants,"missing":0,"violations":failures});
        for mode in ["min", "max"] {
            let selected = points
                .iter()
                .filter(|p| p["mode"] == mode && p["status"] != "waived");
            let mut worst = selected
                .clone()
                .min_by_key(|p| p["slack_fs"].as_i64())
                .cloned()
                .ok_or("E_COVERAGE: no observed check")?;
            for terminal in ["start", "end"] {
                let pin = string(&worst[terminal])?;
                let origin = if let Some((cell, _)) = pin.rsplit_once('/') {
                    self.inv.resources["aliases"][cell.strip_prefix("dut/").unwrap_or(cell)].clone()
                } else {
                    json!([intent.ports[pin].source])
                };
                worst[format!("{terminal}_sources")] = origin;
            }
            view[mode] = json!({"worst":worst,"violations":selected.filter(|p|p["status"]=="VIOLATED").count()});
        }
        view[if intent.spec.is_null() {
            "checks"
        } else {
            "points"
        }] = Value::Array(points);
        Ok(view)
    }
}

struct PathCheck<'a> {
    start: &'a str,
    end: &'a str,
    mode: &'a str,
    clocks: [&'a str; 2],
    fall: [bool; 2],
}

fn gcd(mut a: i64, mut b: i64) -> i64 {
    while b != 0 {
        (a, b) = (b, a % b);
    }
    a
}

impl PathCheck<'_> {
    fn read(&self, intent: &Intent, text: &str) -> Result<Value> {
        let Self {
            start,
            end,
            mode,
            clocks,
            fall,
        } = *self;
        ensure!(
            text.starts_with(&format!("OBSERVED {start} {end}\n"))
                && text.contains(&format!("Path Group: {}\nPath Type: {mode}\n", clocks[1]))
                && text.matches("clock network delay (ideal)").count() == 2,
            "E_COVERAGE: wrong endpoints or clocks"
        );
        let mut times = vec![];
        let mut arrival = vec![];
        let mut required = vec![];
        let mut slacks = vec![];
        let mut seconds = vec![];
        let mut ext = [vec![], vec![]];
        for line in text.lines() {
            let fields: Vec<_> = line.split_whitespace().collect();
            match fields.as_slice() {
                [_, time, "clock", clock, "(rise", "edge)"] => times.push((*time, *clock)),
                [value, "data", "arrival", "time"] => arrival.push(*value),
                [value, "data", "required", "time"] => required.push(*value),
                [value, "slack", flag] => slacks.push((*value, *flag)),
                ["PATH_SECONDS", a, b, s] => seconds.push([*a, *b, *s]),
                [value, .., direction @ ("input" | "output"), "external", "delay"] => {
                    ext[usize::from(*direction == "output")].push(fs_value(value)?)
                }
                _ => (),
            }
        }
        ensure!(
            times.len() == 2,
            "E_EDGE: missing or duplicate edge {times:?}"
        );
        let mut phase = [0; 2];
        let mut period = [0; 2];
        let mut edges = [0; 2];
        for (i, (title, pin)) in [("Startpoint", start), ("Endpoint", end)]
            .into_iter()
            .enumerate()
        {
            let name = clocks[i];
            let clock = &intent.clocks[name];
            let expected = if fall[i] {
                format!("{name}'")
            } else {
                name.into()
            };
            let endpoint = pin.rsplit_once('/').map_or(pin, |(cell, _)| cell);
            inventory_line(text, title, endpoint)?;
            if pin.contains('/') {
                let expected_line = format!(
                    "{title}: {endpoint} (rising edge-triggered flip-flop clocked by {expected})"
                );
                ensure!(
                    text.lines().any(|line| line == expected_line),
                    "E_EDGE: expected {expected_line}"
                );
            }
            phase[i] = if fall[i] { clock.falling } else { clock.rising };
            period[i] = clock.period;
            edges[i] = fs_value(times[i].0)?;
            ensure!(
                times[i].1 == expected && (edges[i] - phase[i]) % period[i] == 0,
                "E_EDGE: expected {expected}, got {:?}",
                times[i]
            );
            let budget = intent
                .ports
                .get(pin)
                .map(|p| if mode == "min" { p.min } else { p.max });
            let delay = budget.map(|v| if i == 0 { v } else { -v });
            ensure!(
                ext[i].iter().copied().eq(delay),
                "E_DELAY: {pin}: expected {delay:?}, got {:?}",
                ext[i]
            );
        }
        let step = gcd(period[0], period[1]);
        let setup = (phase[1] - phase[0] - 1).rem_euclid(step) + 1;
        let interval = if mode == "max" { setup } else { setup - step };
        ensure!(
            edges[1] - edges[0] == interval,
            "E_PHASE: expected {interval} fs, got {edges:?}"
        );
        ensure!(
            arrival.len() == 2
                && required.len() == 2
                && slacks.len() == 1
                && seconds.len() == 1
                && fs_value(arrival[0])? == -fs_value(arrival[1])?
                && required[0] == required[1],
            "E_REPORT: inconsistent arrival/required or slack"
        );
        let (slack, status) = slacks[0];
        let mut raw = [0.0; 3];
        for (i, field) in [arrival[0], required[0], slack].iter().enumerate() {
            let value = seconds[0][i]
                .parse::<f64>()
                .map_err(|e| format!("E_SLACK: {e}"))?;
            ensure!(
                value.is_finite()
                    && (value as f32) as f64 == value
                    && format!("{:.6}", value as f32 / 1e-9f32) == *field,
                "E_SLACK: expected exact ns rendering of {value}, got {field}"
            );
            raw[i] = value;
        }
        let delta = if mode == "max" {
            raw[1] - raw[0]
        } else {
            raw[0] - raw[1]
        };
        let violated = raw[2] < 0.0;
        ensure!(
            ((delta as f32) as f64 == raw[2] || (raw[2] - delta).abs() <= 2e-15)
                && status == if violated { "(VIOLATED)" } else { "(MET)" }
                && (fs_value(slack)? < 0) == violated,
            "E_SLACK: inconsistent path times {raw:?}"
        );
        Ok(
            json!({"arrival_fs":fs_value(arrival[0])?,"required_fs":fs_value(required[0])?,
            "slack_ns":slack,"slack_fs":fs_value(slack)?,"status":if violated{"VIOLATED"}else{"MET"},
            "launch_ns":times[0].0,"capture_ns":times[1].0,"interval_fs":interval}),
        )
    }
}

fn inventory_line(text: &str, title: &str, expected: &str) -> Result<()> {
    let prefix = format!("{title}: ");
    let mut rows = text
        .lines()
        .filter_map(|s| s.strip_prefix(&prefix))
        .filter_map(|s| s.split_whitespace().next());
    ensure!(
        rows.next() == Some(expected) && rows.next().is_none(),
        "E_COVERAGE: wrong {title}, expected {expected}"
    );
    Ok(())
}
