//! An edit can reuse a compiled FIFO, but both models must start with fresh state.
use std::{collections::BTreeMap, sync::Arc};
use xdl::{
    project::{Build, Project},
    sim::{Interpreter, Values},
};

const TOP: &str = include_str!("../examples/uart/UartTx.xdl");
const FIFO: &str = include_str!("../examples/fifo2/next.xdl");

fn replay(warm: &Build, cold: &Build, div: usize, short_stop: bool) {
    let cached = warm.simulation_design().unwrap();
    let clean = cold.simulation_design().unwrap();
    let mut a = Interpreter::new(&cached).unwrap();
    let mut b = Interpreter::new(&clean).unwrap();

    // Samples 1 and 2 reset and enqueue. 00 drives nine low bits from
    // sample 3. Only the start bit of ff is low, immediately after stop.
    let second = 3 + 10 * div - usize::from(short_stop);
    for sample in 1..=3 + 20 * div {
        let valid = matches!(sample, 2 | 3);
        let inputs = Values::from([
            ("rst".into(), u8::from(sample == 1).into()),
            ("valid_in".into(), u8::from(valid).into()),
            (
                "data_in".into(),
                (if sample == 3 { 255u8 } else { 0 }).into(),
            ),
        ]);
        let actual = a.step(&inputs).unwrap();
        assert_eq!(actual, b.step(&inputs).unwrap(), "sample {sample}");
        assert_eq!(actual.before.is_none(), sample == 1);
        if valid {
            assert_eq!(actual.before.unwrap()["ready_in"], 1u8.into());
        }
        let low = (3..3 + 9 * div).contains(&sample) || (second..second + div).contains(&sample);
        assert_eq!(
            actual.after["tx"],
            u8::from(!low).into(),
            "DIV={div} sample {sample}"
        );
    }
}

#[test]
fn divider_comment_fault_and_repair_replay_from_reset() {
    let comment = format!("// UART TX, 8N1.\n{TOP}");
    let fault = comment.replace(
        "(symbol == STOP) & tick",
        "(symbol == STOP) & (phase == DIV - 2)",
    );
    assert_ne!(fault, comment);
    let mut project = Project::default();
    let mut previous: Option<Build> = None;
    for (edit, div, text) in [
        ("base", 3, TOP),
        ("unchanged", 3, TOP),
        ("divider", 8, TOP),
        ("comment", 8, &comment),
        ("fault", 8, &fault),
        ("repair", 8, &comment),
    ] {
        let sources = BTreeMap::from([
            ("UartTx.xdl".into(), text.into()),
            ("Fifo2.xdl".into(), FIFO.into()),
        ]);
        let params = BTreeMap::from([("DIV".into(), div.into())]);
        let build = |p: &mut Project| p.build(&sources, "UartTx.xdl", &params).unwrap();
        let warm = build(&mut project);
        let cold = build(&mut Project::default());
        if let Some(old) = previous {
            for name in ["UartTx", "Fifo2$W$8"] {
                let shared = Arc::ptr_eq(&warm.definitions[name], &old.definitions[name]);
                assert_eq!(
                    shared,
                    name != "UartTx" || edit == "unchanged",
                    "{edit} {name}"
                );
            }
        }
        replay(&warm, &cold, div, edit == "fault");
        previous = Some(warm);
    }
}
