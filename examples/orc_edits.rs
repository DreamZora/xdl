//! Paired, in-process project edits. Measure the top kernel only. Standalone
//! child kernels would change the cache population and the cost of eviction.
#[path = "orc_edits/scenario.rs"]
mod scenario;

use scenario::{edits, inputs, Edit};
use std::{env, time::Instant};
use xumi::{
    project::{Build, Project},
    sim::Values,
};

fn timed<T>(f: impl FnOnce() -> T) -> (T, u128) {
    let start = Instant::now();
    let value = f();
    (value, start.elapsed().as_nanos())
}

struct Run {
    result: xumi::Result<Build>,
    hit: bool,
    samples: usize,
    ns: [u128; 6],
}

fn measure(project: &mut Project, edit: &Edit, rows: &[Values]) -> Run {
    let (result, build_ns) = timed(|| edit.build(project));
    let mut run = Run {
        result,
        hit: false,
        samples: 0,
        ns: [build_ns, 0, 0, 0, 0, 0],
    };
    if let Ok(build) = &run.result {
        let (plan, plan_ns) = timed(|| build.simulation_plan().unwrap());
        run.hit = plan.has_orc();
        assert_eq!(run.hit, build.rebuilt.is_empty(), "{}", edit.name);
        let (mut sim, orc_ns) = timed(|| plan.orc().unwrap());
        assert!(plan.has_orc());
        let (batch, prepare_ns) = timed(|| sim.prepare(rows).unwrap());
        let (trace, replay_ns) = timed(|| sim.replay(&batch).unwrap());
        let ((), check_ns) = timed(|| edit.check(&trace));
        run.samples = trace.len();
        run.ns = [build_ns, plan_ns, orc_ns, prepare_ns, replay_ns, check_ns];
    }
    run
}

impl Run {
    fn print(&self, round: usize, edit: &Edit, first: &str, mode: &str) {
        let outcome = match &self.result {
            Ok(build) => format!(
                "ok,{},{},{},{}",
                build.rebuilt.len(),
                build.reused.len(),
                build.timing_rebound,
                self.hit
            ),
            Err(error) => format!("{},,,,", error.code),
        };
        let [build, plan, orc, prepare, replay, check] = self.ns;
        let total: u128 = self.ns.iter().sum();
        println!(
            "{round},{},{first},{mode},{outcome},{},{build},{plan},{orc},{prepare},{replay},{check},{total}",
            edit.name, self.samples
        );
    }
}

fn main() -> Result<(), &'static str> {
    let args: Vec<_> = env::args().skip(1).collect();
    let rounds = match args.as_slice() {
        [] => Some(10),
        [flag, n] if flag == "--rounds" => n.parse::<usize>().ok(),
        _ => None,
    }
    .filter(|&n| n > 0 && n.is_multiple_of(2))
    .ok_or("usage: orc_edits [--rounds POSITIVE_EVEN_INTEGER]")?;

    let rows = inputs();
    println!("round,edit,first,mode,outcome,rebuilt,reused,timing_rebound,plan_reused,samples,build_ns,plan_ns,orc_ns,prepare_ns,replay_ns,check_ns,total_ns");
    for round in 1..=rounds {
        let mut project = Project::default();
        for (i, edit) in edits().enumerate() {
            // Alternate within a round and invert each pair on the next round.
            let mut clean = Project::default();
            let warm_first = (round + i).is_multiple_of(2);
            let (first, second, a, b) = if warm_first {
                ("warm", "cold", &mut project, &mut clean)
            } else {
                ("cold", "warm", &mut clean, &mut project)
            };
            let a = measure(a, &edit, &rows);
            let b = measure(b, &edit, &rows);
            if warm_first {
                edit.compare(&a.result, &b.result);
            } else {
                edit.compare(&b.result, &a.result);
            }
            a.print(round, &edit, first, first);
            b.print(round, &edit, first, second);
        }
    }
    Ok(())
}
