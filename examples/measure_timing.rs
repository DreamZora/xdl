//! In-memory Pair builds with and without reusable hardware and timing.
//! Run from the repository root. CSV durations are in ns. No RTL or report
//! rendering, disk access, or comparison is charged to the build intervals.
use std::collections::BTreeMap;
use std::fmt::Write;
use std::fs;
use std::sync::Arc;
use std::time::Instant;
use xumi::project::{Build, Project};

const TOP: &str = "examples/hierarchy/Pair.xum";
const BOARD: &str = "examples/timing/Pair.xumt";
const WIDE: &str = "examples/timing/wide.xumt";
const EDITS: [&str; 5] = ["unchanged", "board", "instance", "hardware", "repair"];

#[derive(Clone)]
struct Snapshot {
    sources: BTreeMap<String, String>,
    board: String,
    wide: String,
}

impl Snapshot {
    fn base() -> Self {
        Self {
            sources: [
                TOP,
                "examples/hierarchy/Lane.xum",
                "examples/counter/next.xum",
            ]
            .map(|path| (path.to_owned(), fs::read_to_string(path).unwrap()))
            .into(),
            board: fs::read_to_string(BOARD).unwrap(),
            wide: fs::read_to_string(WIDE).unwrap(),
        }
    }

    fn files(&self) -> [(&str, &str); 2] {
        [(BOARD, &self.board), (WIDE, &self.wide)]
    }

    fn edited(&self, edit: &str) -> Self {
        let mut s = self.clone();
        let (text, old, new) = match edit {
            "unchanged" | "repair" => return s,
            "board" => (&mut s.board, "max 0.6ns", "max 0.7ns"),
            "instance" => (&mut s.wide, "10ns", "period(10ns, rise = 0ns, fall = 4ns)"),
            "hardware" => (s.sources.get_mut(TOP).unwrap(), "run = en_a", "run = !en_a"),
            "conflict" => (&mut s.wide, "10ns", "20ns"),
            _ => panic!("unknown edit {edit}"),
        };
        assert_eq!(text.matches(old).count(), 1, "fixture drift: {old}");
        *text = text.replace(old, new);
        s
    }
}

struct Sample {
    build: Build,
    hardware_ns: u128,
    timing_ns: u128,
    total_ns: u128,
    failure: Option<(xumi::Error, u128)>,
}

fn timed(project: &mut Project, input: &Snapshot, bad: Option<&Snapshot>) -> Sample {
    let params = BTreeMap::new();
    // A rejected edit must preserve the previous successful snapshot. Time
    // that failure separately so the repair is comparable with an unchanged build.
    let failure = bad.map(|s| {
        let files = s.files();
        let start = Instant::now();
        let result = project.build_with_timing(&s.sources, TOP, &params, &files);
        let ns = start.elapsed().as_nanos();
        (result.unwrap_err(), ns)
    });
    let files = input.files();
    let start = Instant::now();
    let result = project.build_profiled(&input.sources, TOP, &params, &files);
    let total_ns = start.elapsed().as_nanos();
    let (build, times) = result.unwrap();
    Sample {
        build,
        hardware_ns: times.hardware.as_nanos(),
        timing_ns: times.timing.as_nanos(),
        total_ns,
        failure,
    }
}

fn verify(edit: &str, base: &Build, cold: &Sample, warm: &Sample) {
    if edit == "repair" {
        let (c, _) = cold.failure.as_ref().unwrap();
        let (w, _) = warm.failure.as_ref().unwrap();
        assert_eq!(w.code, "E_TIMING_CONFLICT");
        assert_eq!(w.source.as_deref(), Some(WIDE));
        assert_eq!((w.at.line, w.at.column), (2, 5));
        assert!(w.message.contains("Pair.wide"), "{w:?}");
        assert_eq!(
            (&c.source, c.at, c.code, &c.message),
            (&w.source, w.at, w.code, &w.message)
        );
    }
    for s in [cold, warm] {
        assert!(s.hardware_ns + s.timing_ns <= s.total_ns);
    }
    let (c, w) = (&cold.build, &warm.build);
    assert!(c.timing_rebound);
    assert_eq!(Arc::ptr_eq(&w.timing, &base.timing), !w.timing_rebound);
    assert_eq!(
        w.timing_rebound,
        matches!(edit, "board" | "instance" | "hardware")
    );
    assert_eq!(base.definitions.len(), 5);
    assert_eq!(c.rebuilt.len(), 5);
    assert!(c.reused.is_empty());
    assert_eq!(w.rebuilt.len(), usize::from(edit == "hardware"));
    assert_eq!(w.reused.len() + w.rebuilt.len(), 5);
    assert_eq!(w.definitions.len(), 5);
    assert_eq!(c.definitions.len(), 5);
    for (name, original) in &base.definitions {
        let reused = edit != "hardware" || name != "Pair";
        assert_eq!(Arc::ptr_eq(original, &w.definitions[name]), reused);
        assert_eq!(w.reused.contains(name), reused);
        assert_eq!(w.rebuilt.contains(name), !reused);
        assert!(c.rebuilt.contains(name));
    }
    let ir = w.dump();
    assert_eq!(c.dump(), ir);
    assert_eq!(ir == base.dump(), edit != "hardware");
    for target in ["sv", "v"] {
        let output = w.rtl(target, true, false).unwrap();
        assert_eq!(output, c.rtl(target, true, false).unwrap());
        assert_eq!(
            output == base.rtl(target, true, false).unwrap(),
            edit != "hardware"
        );
    }

    let report = w.timing_json();
    assert_eq!(report, c.timing_json());
    let a = report["io_budgets"]
        .as_array()
        .unwrap()
        .iter()
        .find(|item| item["port"] == "a")
        .unwrap();
    assert_eq!(a["min_ns"], "-3/10");
    assert_eq!(
        a["terms"]["trace_max_ns"],
        if edit == "board" { "7/10" } else { "3/5" }
    );
    assert_eq!(a["max_ns"], if edit == "board" { "17/10" } else { "8/5" });
    let wide = report["clock_bindings"]
        .as_array()
        .unwrap()
        .iter()
        .find(|item| item["instance"] == "Pair.wide")
        .unwrap();
    assert_eq!(wide["root_port"], "clk");
    assert_eq!(wide["sources"][0]["file"], WIDE);
    assert_eq!(wide["sources"][0]["explicit_waveform"], edit == "instance");
}

fn measure(rounds: usize) -> String {
    let mut csv = String::from(concat!(
        "edit,round,first,cold_hardware_ns,warm_hardware_ns,cold_timing_ns,warm_timing_ns,",
        "cold_total_ns,warm_total_ns,cold_rebuilt,warm_rebuilt,cold_rebound,warm_rebound,",
        "cold_conflict_ns,warm_conflict_ns\n"
    ));
    let base = Snapshot::base();
    let conflict = base.edited("conflict");
    for (i, edit) in EDITS.into_iter().enumerate() {
        let input = base.edited(edit);
        let bad = (edit == "repair").then_some(&conflict);
        let mut project = Project::default();
        timed(&mut project, &base, None);
        timed(&mut project, &input, bad);
        for round in 1..=rounds {
            let previous = project
                .build_with_timing(&base.sources, TOP, &BTreeMap::new(), &base.files())
                .unwrap();
            let mut fresh = Project::default();
            let (first, cold, warm) = if (round + i) % 2 == 0 {
                (
                    "cold",
                    timed(&mut fresh, &input, bad),
                    timed(&mut project, &input, bad),
                )
            } else {
                let warm = timed(&mut project, &input, bad);
                ("warm", timed(&mut fresh, &input, bad), warm)
            };
            verify(edit, &previous, &cold, &warm);
            let failed = |s: &Sample| {
                s.failure
                    .as_ref()
                    .map(|(_, ns)| ns.to_string())
                    .unwrap_or_default()
            };
            writeln!(
                csv,
                "{edit},{round},{first},{},{},{},{},{},{},{},{},{},{},{},{}",
                cold.hardware_ns,
                warm.hardware_ns,
                cold.timing_ns,
                warm.timing_ns,
                cold.total_ns,
                warm.total_ns,
                cold.build.rebuilt.len(),
                warm.build.rebuilt.len(),
                cold.build.timing_rebound,
                warm.build.timing_rebound,
                failed(&cold),
                failed(&warm)
            )
            .unwrap();
        }
    }
    csv
}

fn main() {
    print!("{}", measure(101));
}

#[test]
fn every_edit_and_repair_matches_a_clean_build_in_both_orders() {
    let csv = measure(2);
    let mut rows = csv.lines().skip(1);
    for edit in EDITS {
        let mut orders = Vec::new();
        for _ in 0..2 {
            let fields: Vec<_> = rows.next().unwrap().split(',').collect();
            assert_eq!(fields.len(), 15);
            assert_eq!(fields[0], edit);
            orders.push(fields[2]);
            assert!(fields[13..]
                .iter()
                .all(|s| s.is_empty() == (edit != "repair")));
        }
        assert_ne!(orders[0], orders[1]);
    }
    assert_eq!(rows.next(), None);
}
