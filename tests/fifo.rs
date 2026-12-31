//! A next-state equation reads the old register, even if the equation for that
//! register has already appeared. Check every ordering of the four FIFO updates.
use std::collections::BTreeMap;
use xumi::{compile, dump, rtl};

const FIFO: &str = include_str!("../examples/fifo2/next.xum");

#[test]
fn every_fifo_order_has_the_same_drivers() {
    let params = BTreeMap::from([("W".into(), 17u32.into())]);
    let original = compile("fifo.xum", FIFO, &params).unwrap();
    let expected = rtl::emit(&original, "sv", false).unwrap();
    let lines: Vec<_> = FIFO
        .lines()
        .filter(|l| l.trim_start().starts_with("next "))
        .collect();
    assert_eq!(lines.len(), 4);
    let mut tested = 0;
    for a in 0..4 {
        for b in (0..4).filter(|&i| i != a) {
            for c in (0..4).filter(|&i| i != a && i != b) {
                let d = 6 - a - b - c;
                let reordered = [lines[a], lines[b], lines[c], lines[d]].join("\n");
                let text = FIFO.replace(&lines.join("\n"), &reordered);
                let graph = compile("fifo.xum", &text, &params).unwrap();
                assert_eq!(rtl::emit(&graph, "sv", false).unwrap(), expected);
                let ir = dump(&graph);
                for name in ["front", "rear", "full", "occupied"] {
                    let reg = &ir["signals"][name];
                    let next = &ir["nodes"][reg["next"].as_u64().unwrap() as usize];
                    let line = next["at"]["line"].as_u64().unwrap() as usize;
                    assert!(text
                        .lines()
                        .nth(line - 1)
                        .unwrap()
                        .contains(&format!("next {name} =")));
                }
                tested += 1;
            }
        }
    }
    assert_eq!(tested, 24);
}

#[test]
fn one_driver_per_destination() {
    for (from, to, code) in [
        ("next full", "next occupied", "E_DUP"),
        ("next rear", "drive rear", "E_NAME"),
        ("drive ready_in", "next ready_in", "E_NAME"),
        ("full | keep_front", "full | ready_in", "E_NAME"),
        ("next full = append | (full & !pop)", "", "E_MISSING"),
    ] {
        let text = FIFO.replace(from, to);
        assert_eq!(
            compile("fifo", &text, &BTreeMap::new()).unwrap_err().code,
            code
        );
    }
}
