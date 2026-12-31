//! Shared inputs for the library replay test and the in-memory UART measurement.
use std::{collections::BTreeMap, sync::Arc};
use xumi::{
    project::{Build, Project},
    sim::{Sample, Values},
};

pub struct Snapshot {
    pub name: &'static str,
    pub div: usize,
    sources: BTreeMap<String, String>,
    params: Values,
}

pub fn snapshots() -> [Snapshot; 6] {
    let top = include_str!("UartTx.xum");
    let comment = format!("// UART TX, 8N1.\n{top}");
    let fault = comment.replace(
        "(symbol == STOP) & tick",
        "(symbol == STOP) & (phase == DIV - 2)",
    );
    assert_ne!(fault, comment);
    [
        ("base", 3, top),
        ("unchanged", 3, top),
        ("divider", 8, top),
        ("comment", 8, &comment),
        ("fault", 8, &fault),
        ("repair", 8, &comment),
    ]
    .map(|(name, div, text)| Snapshot {
        name,
        div,
        sources: BTreeMap::from([
            ("UartTx.xum".into(), text.into()),
            ("Fifo2.xum".into(), include_str!("../fifo2/next.xum").into()),
        ]),
        params: BTreeMap::from([("DIV".into(), div.into())]),
    })
}

impl Snapshot {
    pub fn build(&self, project: &mut Project) -> Build {
        project
            .build(&self.sources, "UartTx.xum", &self.params)
            .unwrap()
    }

    pub fn check_reuse(&self, previous: Option<&Build>, current: &Build) {
        assert_eq!(current.definitions.len(), 2);
        for name in ["UartTx", "Fifo2$W$8"] {
            let reused = previous.is_some() && (name != "UartTx" || self.name == "unchanged");
            assert_eq!(current.reused.iter().any(|s| s == name), reused);
            assert_eq!(current.rebuilt.iter().any(|s| s == name), !reused);
            if let Some(old) = previous {
                let shared = Arc::ptr_eq(&current.definitions[name], &old.definitions[name]);
                assert_eq!(shared, reused, "{} {name}", self.name);
            }
        }
    }
}

pub fn vectors(div: usize, short_stop: bool) -> Vec<(Values, Sample)> {
    // Samples 1 and 2 reset and enqueue. 00 drives nine low bits from
    // sample 3. Only the start bit of ff is low, immediately after stop.
    let second = 3 + 10 * div - usize::from(short_stop);
    let mut before = None;
    (1..=3 + 20 * div)
        .map(|sample| {
            let valid = matches!(sample, 2 | 3);
            let byte = if sample == 3 { 255u8 } else { 0 };
            let inputs = Values::from([
                ("rst".into(), u8::from(sample == 1).into()),
                ("valid_in".into(), u8::from(valid).into()),
                ("data_in".into(), byte.into()),
            ]);
            let low =
                (3..3 + 9 * div).contains(&sample) || (second..second + div).contains(&sample);
            let after = Values::from([
                ("ready_in".into(), 1u8.into()),
                ("tx".into(), u8::from(!low).into()),
            ]);
            let old = before.replace(after.clone());
            (inputs, Sample { before: old, after })
        })
        .collect()
}
