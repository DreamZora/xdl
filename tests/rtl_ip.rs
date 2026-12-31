//! Native path selection is independent of external tools. The hardware
//! acceptance in experiments/stage133 uses real Yosys, Icarus and vvp.
use std::{collections::BTreeMap, process::Command};
use xumi::{project::Project, rtl::CellInstance};

#[test]
fn a_shared_branch_and_its_same_named_leaf_are_not_replaced_together() {
    let sources = BTreeMap::from([
        (
            "leaf.xum".into(),
            "module leaf(in a:bit,out y:bit){drive y=a}".into(),
        ),
        (
            "side.xum".into(),
            "module side(in a:bit,out y:bit){inst lane=leaf(a=a) drive y=lane.y}".into(),
        ),
        (
            "top.xum".into(),
            "module top(in d:bit,out q:bit){inst m=side(a=d) inst n=side(a=m.y) drive q=n.y}"
                .into(),
        ),
    ]);
    let build = Project::default()
        .build(&sources, "top.xum", &BTreeMap::new())
        .unwrap();
    let mut external = CellInstance {
        logical: "top.m.lane".into(),
        cell: "leaf".into(),
        parameters: BTreeMap::new(),
        pins: BTreeMap::from([("A".into(), "a".into()), ("Y".into(), "y".into())]),
    };
    for lang in ["v", "sv"] {
        let original = build.rtl(lang, true, false).unwrap();
        let rtl = build.rtl_with_instance(lang, true, &external).unwrap();
        assert_eq!(rtl.text.matches("leaf physical(").count(), 1);
        assert!(rtl.text.contains("xumi_logical_leaf lane("));
        assert!(rtl.text.contains("xumi_bound_leaf lane("));
        assert!(rtl.text.contains("side n("));
        assert!(rtl.text.contains("xumi_bound_side m("));
        let lines = rtl.text.lines().collect::<Vec<_>>();
        assert!(lines[rtl.binding_line - 1].contains("leaf physical(.A(a), .Y(y))"));
        for name in ["a", "y"] {
            let pos = &rtl.bound_connections[name][lang];
            let at = |k: &str| pos[k].as_u64().unwrap() as usize - 1;
            let line = lines[at("line")];
            assert!(line.contains("xumi_bound_leaf lane("));
            assert_eq!(&line[at("column")..at("end_column")], name);
        }
        assert_eq!(build.rtl(lang, true, false).unwrap(), original);
    }
    for path in ["top.m", "top.n.unknown", "side.lane"] {
        external.logical = path.into();
        assert_eq!(
            build
                .rtl_with_instance("v", true, &external)
                .err()
                .unwrap()
                .code,
            "E_BIND"
        );
    }
}

#[test]
fn model_and_tool_choices_are_explicit() {
    for (args, code) in [
        (
            vec![
                "--module",
                "Blink",
                "--rtl",
                "blink.sv",
                "--sim",
                "run.jsonl",
            ],
            "E_MODEL",
        ),
        (vec!["--module", "Blink", "--rtl", "blink.sv"], "E_TOOL"),
        (
            vec![
                "--module",
                "bad; stat",
                "--rtl",
                "blink.sv",
                "--yosys",
                "missing",
            ],
            "E_NAME",
        ),
        (vec!["-P", "W=1", "-P", "W=2"], "E_PARAM"),
        (vec!["--out", "bound.v"], "E_USAGE"),
    ] {
        let result = Command::new(env!("CARGO_BIN_EXE_xumi"))
            .env_clear()
            .arg("rtl_ip")
            .args(args)
            .output()
            .unwrap();
        assert_eq!(result.status.code(), Some(2));
        assert!(result.stderr.is_empty());
        let report: serde_json::Value = serde_json::from_slice(&result.stdout).unwrap();
        assert_eq!(report["status"], "error");
        assert!(report["error"].as_str().unwrap().contains(code), "{report}");
    }
}
