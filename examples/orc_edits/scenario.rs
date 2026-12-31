//! One cumulative edit stream for the regression and the paired measurement.
use std::collections::BTreeMap;
use xumi::{
    project::{Build, Project},
    sim::{OrcTrace, Values},
    Result,
};

const BANK: &str = r#"
module Bank[W: pos = 4](in clk:clock, in rst:reset, in run:bit,
    out a:uint[W], out b:uint[W], out y:bit) {
    sync rising(clk) reset high(rst) {
        inst left = Lane[W=W](clk=clk, rst=rst, run=run)
        inst right = Lane[W=W](clk=clk, rst=rst, run=!run)
        inst other = Other(x=run)
        drive a = left.data
        drive b = right.data
        drive y = other.y
    }
}
"#;
const COUNTER: &str = include_str!("../counter/next.xum");
const LANE: &str = include_str!("../hierarchy/Lane.xum");
const OTHER: &str = "module Other(in x:bit, out y:bit) { drive y = !x }";

pub fn pins<const N: usize>(pairs: [(&str, u32); N]) -> Values {
    pairs
        .into_iter()
        .map(|(k, v)| (k.into(), v.into()))
        .collect()
}

pub struct Edit {
    pub name: &'static str,
    files: BTreeMap<String, String>,
    params: Values,
    timing: String,
    width: u32,
    stride: u32,
    invert: bool,
}

pub fn edits() -> impl Iterator<Item = Edit> {
    let (mut width, mut stride, mut invert) = (4, 1, true);
    let mut counter = COUNTER.to_owned();
    let mut timing = "timing for Bank { clock clk = 10ns }";
    [
        "initial",
        "unchanged",
        "parameter",
        "comment",
        "leaf",
        "other",
        "timing",
        "error",
        "repair",
    ]
    .into_iter()
    .map(move |name| {
        match name {
            "parameter" => width = 6,
            "comment" => counter.insert_str(0, "// shift source spans\n"),
            "leaf" => {
                counter = counter.replace("count +% 1", "count +% 3");
                stride = 3;
            }
            "other" => invert = false,
            "timing" => timing = "timing for Bank { clock clk = 12ns }",
            _ => (),
        }
        let leaf = if name == "error" {
            counter.replace("count +% 3", "missing_pin")
        } else {
            counter.clone()
        };
        let other = if invert {
            OTHER.to_owned()
        } else {
            OTHER.replace("!x", "x")
        };
        Edit {
            name,
            files: BTreeMap::from([
                ("Bank.xum".into(), BANK.into()),
                ("Lane.xum".into(), LANE.into()),
                ("Counter.xum".into(), leaf),
                ("Other.xum".into(), other),
            ]),
            params: pins([("W", width)]),
            timing: timing.into(),
            width,
            stride,
            invert,
        }
    })
}

const SAMPLES: usize = 128;

pub fn inputs() -> Vec<Values> {
    (0..SAMPLES)
        .map(|i| {
            pins([
                ("rst", u32::from(i == 0 || i == 73)),
                ("run", u32::from(i % 3 != 0)),
            ])
        })
        .collect()
}

impl Edit {
    pub fn build(&self, project: &mut Project) -> Result<Build> {
        project.build_with_timing(
            &self.files,
            "Bank.xum",
            &self.params,
            &[("board.xumt", &self.timing)],
        )
    }

    // Both runs must independently satisfy the pin-level reference. The two
    // lanes count complementary enables, wrapping at both selected widths.
    pub fn check(&self, trace: &OrcTrace) {
        assert_eq!(trace.len(), SAMPLES);
        let (mut a, mut b) = (0u128, 0u128);
        for i in 0..SAMPLES {
            let run = i % 3 != 0;
            let y = u128::from(run ^ self.invert);
            let before = [a, b, y];
            assert_eq!(
                trace.before(i),
                (i != 0).then_some(before.as_slice()),
                "{} sample {i} before [a,b,y]",
                self.name
            );
            if i == 0 || i == 73 {
                (a, b) = (0, 0);
            } else {
                let selected = if run { &mut a } else { &mut b };
                *selected = (*selected + u128::from(self.stride)) % (1 << self.width);
            }
            assert_eq!(
                trace.after(i),
                [a, b, y],
                "{} sample {i} after [a,b,y]",
                self.name
            );
        }
    }

    pub fn compare(&self, warm: &Result<Build>, cold: &Result<Build>) {
        if self.name == "error" {
            let error = warm.as_ref().unwrap_err();
            assert_eq!(error.code, "E_NAME");
            assert_eq!(error.source.as_deref(), Some("Counter.xum"));
            assert_eq!(
                format!("{error:?}"),
                format!("{:?}", cold.as_ref().unwrap_err())
            );
            return;
        }
        let (warm, cold) = (warm.as_ref().unwrap(), cold.as_ref().unwrap());
        let order = vec![
            format!("Counter$W${}", self.width),
            format!("Lane$W${}", self.width),
            "Other".into(),
            "Bank".into(),
        ];
        assert_eq!(cold.order, order);
        assert_eq!(cold.rebuilt, order);
        assert!(cold.reused.is_empty() && cold.timing_rebound);
        let (rebuilt, reused): (Vec<_>, Vec<_>) =
            order.iter().cloned().partition(|symbol| match self.name {
                "initial" => true,
                "parameter" | "comment" | "leaf" => symbol != "Other",
                "other" => symbol == "Other" || symbol == "Bank",
                "unchanged" | "timing" | "repair" => false,
                _ => unreachable!(),
            });
        assert_eq!(warm.order, order);
        assert_eq!(warm.rebuilt, rebuilt, "{}", self.name);
        assert_eq!(warm.reused, reused, "{}", self.name);
        assert_eq!(
            warm.timing_rebound,
            !rebuilt.is_empty() || self.name == "timing"
        );
        assert_eq!(warm.dump(), cold.dump());
        assert_eq!(warm.timing_json(), cold.timing_json());
    }
}
