//! Read selected timing evidence from the nextpnr SDF writer.
use std::collections::{BTreeMap, BTreeSet};

#[derive(Default)]
pub(super) struct Arcs {
    pub(super) paths: BTreeMap<(String, String), u64>,
    pub(super) checks: BTreeSet<(String, String, String, String)>,
}

fn triplet(s: &str) -> Result<u64, String> {
    let delay = s
        .strip_prefix('(')
        .and_then(|v| v.split(':').next())
        .and_then(|v| v.parse::<u64>().ok())
        .ok_or_else(|| format!("invalid SDF delay {s}"))?;
    if s != format!("({delay}:{delay}:{delay})") {
        return Err(format!("unsupported SDF triplet {s}"));
    }
    Ok(delay)
}

// nextpnr emits one cell instance and two identical integer delay triplets
// per IOPATH. Reject unsupported forms instead of assuming a missing delay
// is zero. Only arcs within the selected cell enter the denominator.
pub(super) fn delays(text: &str, cell: &str, kind: &str) -> Result<Arcs, String> {
    let mut timescale = false;
    let mut inside = false;
    let mut seen = false;
    let mut cell_type = "";
    let mut arcs = Arcs::default();
    for line in text.lines().map(str::trim) {
        if line.starts_with("(TIMESCALE ") {
            if timescale || line != "(TIMESCALE 1ps)" {
                return Err("expected one 1ps SDF timescale".into());
            }
            timescale = true;
        }
        if line == "(CELL" {
            inside = false;
            cell_type = "";
        }
        if let Some(name) = line
            .strip_prefix("(CELLTYPE \"")
            .and_then(|s| s.strip_suffix("\")"))
        {
            cell_type = name;
        }
        if let Some(name) = line
            .strip_prefix("(INSTANCE ")
            .and_then(|s| s.strip_suffix(')'))
        {
            inside = name.replace('\\', "") == cell;
            if inside {
                if seen || cell_type != kind {
                    return Err(format!("incorrect SDF instance {cell}"));
                }
                seen = true;
            }
        }
        if inside && line.starts_with("(IOPATH ") {
            let tokens = line.split_whitespace().collect::<Vec<_>>();
            let [_, input, output, rise, fall] = &tokens[..] else {
                return Err(format!("invalid IOPATH {line}"));
            };
            let ps = triplet(rise)?;
            if *fall != format!("{rise})")
                || arcs
                    .paths
                    .insert((input.to_string(), output.to_string()), ps)
                    .is_some()
            {
                return Err(format!("ambiguous SDF delay {line}"));
            }
        }
        if inside && line.starts_with("(SETUPHOLD ") {
            let tokens = line.split_whitespace().collect::<Vec<_>>();
            let [_, data_edge, pin, clock_edge, clock, setup, hold] = &tokens[..] else {
                return Err(format!("invalid SETUPHOLD {line}"));
            };
            triplet(setup)?;
            triplet(hold.strip_suffix(')').ok_or("invalid SETUPHOLD duration")?)?;
            let edge = |s: &str| match s {
                "(posedge" => Ok("posedge".to_owned()),
                "(negedge" => Ok("negedge".to_owned()),
                _ => Err(format!("unsupported SDF event {s}")),
            };
            let name = |s: &str| {
                s.strip_suffix(')')
                    .map(str::to_string)
                    .ok_or_else(|| format!("missing SDF pin {s}"))
            };
            if !arcs.checks.insert((
                edge(data_edge)?,
                name(pin)?,
                edge(clock_edge)?,
                name(clock)?,
            )) {
                return Err(format!("duplicate SETUPHOLD {line}"));
            }
        }
    }
    if !timescale {
        return Err("missing SDF time unit".into());
    }
    Ok(arcs)
}

#[cfg(test)]
mod tests {
    use super::delays;

    #[test]
    fn arc_is_bound_to_the_exact_instance_clock_and_data_edges() {
        let text = r#"(TIMESCALE 1ps)
(CELL
  (CELLTYPE "op")
  (INSTANCE wrong)
  (IOPATH A Q (1:1:1) (1:1:1))
)
(CELL
  (CELLTYPE "op")
  (INSTANCE selected)
  (IOPATH B Q (5:5:5) (5:5:5))
  (SETUPHOLD (negedge D) (posedge C) (4:4:4) (0:0:0))
)"#;
        let inspect = |source: &str| delays(source, "selected", "op");
        let arcs = inspect(text).unwrap();
        assert_eq!(arcs.paths.len(), 1);
        assert_eq!(arcs.paths[&("B".into(), "Q".into())], 5);
        assert!(arcs.checks.contains(&(
            "negedge".into(),
            "D".into(),
            "posedge".into(),
            "C".into()
        )));
        for broken in [
            text.replace("1ps", "1ns"),
            text.replace("wrong", "selected"),
            text.replace("5:5:5", "5:6:7"),
            text.replace("(posedge C)", "(fall C)"),
        ] {
            assert!(inspect(&broken).is_err());
        }
    }
}
