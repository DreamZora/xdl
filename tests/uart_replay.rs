//! An edit can reuse a compiled FIFO, but both models must start with fresh state.
#[path = "../examples/uart/bench.rs"]
mod bench;
use xumi::{project::Project, sim::Interpreter};

#[test]
fn divider_comment_fault_and_repair_replay_from_reset() {
    let mut project = Project::default();
    let mut previous = None;
    for input in bench::snapshots() {
        let warm = input.build(&mut project);
        let cold = input.build(&mut Project::default());
        input.check_reuse(previous.as_ref(), &warm);
        let cached = warm.simulation_design().unwrap();
        let clean = cold.simulation_design().unwrap();
        let mut a = Interpreter::new(&cached).unwrap();
        let mut b = Interpreter::new(&clean).unwrap();
        let vectors = bench::vectors(input.div, input.name == "fault");
        for (i, (pins, expected)) in vectors.into_iter().enumerate() {
            let actual = a.step(&pins).unwrap();
            assert_eq!(
                actual,
                b.step(&pins).unwrap(),
                "{} sample {}",
                input.name,
                i + 1
            );
            assert_eq!(actual, expected, "{} sample {}", input.name, i + 1);
        }
        previous = Some(warm);
    }
}
