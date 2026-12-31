//! Measure the four Pair edits in memory. Run the release example with no
//! arguments for paired timings, or --peaks for separate Linux RSS probes.
use num_bigint::BigUint;
use std::collections::{BTreeMap, BTreeSet};
use std::env;
use std::fmt::Write;
use std::fs;
use std::process::Command;
use std::time::Instant;
use xumi::project::{Build, Project};

const TOP: &str = "examples/hierarchy/Pair.xum";
const LANE: &str = "examples/hierarchy/Lane.xum";
const LEAF: &str = "examples/counter/next.xum";
const EDITS: [&str; 4] = ["unchanged", "enable", "width", "leaf"];
const ROUNDS: usize = 101;

#[derive(Clone)]
struct Snapshot {
    sources: BTreeMap<String, String>,
    params: BTreeMap<String, BigUint>,
}

fn snapshots(edit: &str) -> (Snapshot, Snapshot) {
    let base = Snapshot {
        sources: [TOP, LANE, LEAF]
            .map(|path| (path.to_string(), fs::read_to_string(path).unwrap()))
            .into(),
        params: BTreeMap::new(),
    };
    let mut target = base.clone();
    let mut patch = |path: &str, old: &str, new: &str| {
        let text = target.sources.get_mut(path).unwrap();
        assert_eq!(text.matches(old).count(), 1, "fixture drift in {path}");
        *text = text.replace(old, new);
    };
    match edit {
        "unchanged" => (),
        "enable" => patch(TOP, "run = en_a", "run = !en_a"),
        "width" => {
            target.params.insert("W".into(), 16u32.into());
        }
        "leaf" => patch(LEAF, "count +% 1", "count +% 2"),
        _ => panic!("unknown edit {edit}"),
    }
    (base, target)
}

struct Sample {
    build_ns: u128,
    total_ns: u128,
    build: Build,
    sv: String,
}

fn timed(project: &mut Project, input: &Snapshot) -> Sample {
    let start = Instant::now();
    let build = project.build(&input.sources, TOP, &input.params).unwrap();
    let build_ns = start.elapsed().as_nanos();
    let sv = build.rtl("sv", true, false).unwrap();
    let total_ns = start.elapsed().as_nanos();
    Sample {
        build_ns,
        total_ns,
        build,
        sv,
    }
}

fn verify_cache(build: &Build, edit: &str, warm: bool) {
    let widths = if edit == "width" { [16, 32] } else { [8, 16] };
    let mut all = BTreeSet::from(["Pair".to_string()]);
    for w in widths {
        all.insert(format!("Lane$W${w}"));
        all.insert(format!("Counter$W${w}"));
    }
    let rebuilt = match (warm, edit) {
        (true, "unchanged") => BTreeSet::new(),
        (true, "enable") => BTreeSet::from(["Pair".into()]),
        (true, "width") => {
            BTreeSet::from(["Pair".into(), "Lane$W$32".into(), "Counter$W$32".into()])
        }
        _ => all.clone(),
    };
    assert_eq!(build.top, "Pair");
    assert_eq!(
        build.definitions.keys().cloned().collect::<BTreeSet<_>>(),
        all
    );
    let mut actual = build.rebuilt.clone();
    actual.sort();
    assert_eq!(actual, rebuilt.iter().cloned().collect::<Vec<_>>());
    let mut actual = build.reused.clone();
    actual.sort();
    assert_eq!(
        actual,
        all.difference(&rebuilt).cloned().collect::<Vec<_>>()
    );
}

fn compare(cold: &Sample, warm: &Sample, edit: &str) {
    verify_cache(&cold.build, edit, false);
    verify_cache(&warm.build, edit, true);
    assert_eq!(cold.sv, warm.sv);
    assert_eq!(
        cold.build.rtl("v", true, false).unwrap(),
        warm.build.rtl("v", true, false).unwrap()
    );
    assert_eq!(cold.build.dump(), warm.build.dump());
    assert_eq!(cold.build.signature(), warm.build.signature());
}

fn timings() -> String {
    let mut csv = String::from("edit,round,first,cold_build_ns,warm_build_ns,cold_total_ns,warm_total_ns,cold_rebuilt,warm_rebuilt\n");
    for (i, edit) in EDITS.iter().enumerate() {
        let (base, input) = snapshots(edit);
        let mut project = Project::default();
        let mut times = Vec::with_capacity(ROUNDS);
        // Both edit directions are exercised before recording the first pair.
        timed(&mut project, &base);
        timed(&mut project, &input);
        for round in 1..=ROUNDS {
            timed(&mut project, &base);
            let mut fresh = Project::default();
            // Alternate order; each scenario gets 50 or 51 cold-first rounds.
            let (first, cold, warm) = if (round + i) % 2 == 0 {
                (
                    "cold",
                    timed(&mut fresh, &input),
                    timed(&mut project, &input),
                )
            } else {
                let warm = timed(&mut project, &input);
                ("warm", timed(&mut fresh, &input), warm)
            };
            compare(&cold, &warm, edit);
            times.push([cold.build_ns, warm.build_ns, cold.total_ns, warm.total_ns]);
            writeln!(
                csv,
                "{edit},{round},{first},{},{},{},{},{},{}",
                cold.build_ns,
                warm.build_ns,
                cold.total_ns,
                warm.total_ns,
                cold.build.rebuilt.len(),
                warm.build.rebuilt.len()
            )
            .unwrap();
        }
        for (j, metric) in [
            "cold build",
            "warm build",
            "cold build + SV",
            "warm build + SV",
        ]
        .iter()
        .enumerate()
        {
            let mut ns: Vec<_> = times.iter().map(|row| row[j]).collect();
            ns.sort_unstable();
            let p50 = ns[ROUNDS / 2] as f64 / 1000.;
            let p95 = ns[(ROUNDS * 95).div_ceil(100) - 1] as f64 / 1000.;
            eprintln!("{edit}: {metric} P50 {p50:.3} us, P95 {p95:.3} us");
        }
    }
    csv
}

// VmHWM is process-wide. Start a fresh process per measurement to avoid
// charging a previous edit or a previous IR dump to the next build.
fn peak(edit: &str, warm: bool) -> u64 {
    let (base, input) = snapshots(edit);
    let mut project = Project::default();
    if warm {
        timed(&mut project, &base);
    }
    let result = timed(&mut project, &input);
    let status = fs::read_to_string("/proc/self/status").expect("Linux procfs required");
    verify_cache(&result.build, edit, warm);
    let hwm = status
        .lines()
        .find_map(|s| s.strip_prefix("VmHWM:"))
        .expect("missing VmHWM");
    hwm.trim().strip_suffix(" kB").unwrap().parse().unwrap()
}

fn peaks() -> String {
    let exe = env::current_exe().unwrap();
    let mut csv = String::from("edit,cold_peak_kib,warm_peak_kib\n");
    for edit in EDITS {
        let probe = |mode: &str| {
            let result = Command::new(&exe)
                .args(["--peak", edit, mode])
                .output()
                .unwrap();
            assert!(result.status.success(), "{result:?}");
            String::from_utf8(result.stdout)
                .unwrap()
                .trim()
                .parse::<u64>()
                .unwrap()
        };
        writeln!(csv, "{edit},{},{}", probe("cold"), probe("warm")).unwrap();
    }
    csv
}

fn main() {
    match env::args().skip(1).collect::<Vec<_>>().as_slice() {
        [] => print!("{}", timings()),
        [arg] if arg == "--peaks" => print!("{}", peaks()),
        [arg, edit, mode] if arg == "--peak" && matches!(mode.as_str(), "cold" | "warm") => {
            println!("{}", peak(edit, mode == "warm"));
        }
        _ => panic!("usage: measure_project [--peaks]"),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn all_edits_match_clean_builds() {
        for edit in EDITS {
            let (base, input) = snapshots(edit);
            let mut project = Project::default();
            let initial = timed(&mut project, &base);
            let warm = timed(&mut project, &input);
            let cold = timed(&mut Project::default(), &input);
            compare(&cold, &warm, edit);
            assert_eq!(initial.sv == warm.sv, edit == "unchanged");
        }
    }
}
