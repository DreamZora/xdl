#![cfg(feature = "native")]
//! Indexed instances carry data forward and readiness backward. A separate
//! record output crosses the hierarchy and is consumed by a pure function.
use std::collections::BTreeMap;
use xdl::{
    project::{Build, Project},
    sim::Values,
};
const TOP: &str =
    "module Top[N:pos=3,W:pos=3](sink a:Link,source b:Link,in cmd:Mode,out debug:uint[W+1]) {
    enum Mode { Copy, Add, Zero }
    struct Word { valid:bit, data:uint[W] }
    interface Link { out data:uint[W], out valid:bit, in ready:bit }
    fn snapshot(packet:Word) -> uint[W+1] {return pack(packet)}
    for i in N {
        if i==0 { let d[i]=a.data let v[i]=a.valid }
        else { let d[i]=unit[i-1].b.data let v[i]=unit[i-1].b.valid }
        if i==N-1 { let back[i]=b.ready }
        else { let back[i]=unit[i+1].a.ready }
        inst unit[i]=Cell[W=W](a.data=d[i],a.valid=v[i],b.ready=back[i],cmd=cmd)
        let view[i]=snapshot(unit[i].packet)
    }
    drive a.ready=unit[0].a.ready
    drive b.valid=unit[N-1].b.valid
    drive b.data=unit[N-1].b.data
    drive debug=view[N-1]
}
";
const CELL: &str = "module Cell[W:pos=3](sink a:Link,source b:Link,in cmd:Mode,out packet:Word) {
    enum Mode { Copy, Add, Zero }
    struct Word { valid:bit, data:uint[W] }
    interface Link { out data:uint[W], out valid:bit, in ready:bit }
    fn transform(word:Word, op:Mode) -> Word {
        let next_data=op==Mode.Copy ? word.data : (op==Mode.Add ? word.data +% 1 : 0)
        return Word(data=next_data, valid=word.valid & enum_valid(op))
    }
    let result:Word=transform(Word(valid=a.valid,data=a.data),cmd)
    drive b.data=result.data
    drive b.valid=result.valid
    drive a.ready=b.ready
    drive packet=result
}
";
fn build(project: &mut Project, cell: &str, n: u32, w: u32) -> xdl::Result<Build> {
    let files = BTreeMap::from([
        ("Top.xdl".into(), TOP.into()),
        ("Cell.xdl".into(), cell.into()),
    ]);
    let params = BTreeMap::from([("N".into(), n.into()), ("W".into(), w.into())]);
    project.build(&files, "Top.xdl", &params)
}

#[test]
fn same_name_is_not_enough_to_diagnose_a_layout_change() {
    let mut p = Project::default();
    let initial = build(&mut p, CELL, 3, 3).unwrap();
    for (from, to, line, word, expected) in [
        (
            "valid:bit, data:uint[W]",
            "data:uint[W], valid:bit",
            12,
            "packet",
            "Word field 1 (valid vs data)",
        ),
        (
            "Copy, Add",
            "Add, Copy",
            11,
            "cmd",
            "Mode code 0 (Add vs Copy)",
        ),
    ] {
        let changed = CELL.replace(from, to);
        let hot = build(&mut p, &changed, 3, 3).unwrap_err();
        let cold = build(&mut Project::default(), &changed, 3, 3).unwrap_err();
        assert_eq!(format!("{hot:?}"), format!("{cold:?}"));
        assert_eq!(
            (hot.code, hot.source.as_deref(), hot.at.line),
            ("E_TYPE", Some("Top.xdl"), line)
        );
        assert_eq!(
            &TOP.lines().nth(line - 1).unwrap()[hot.at.column - 1..hot.at.end_column - 1],
            word
        );
        assert!(hot.message.contains(expected), "{hot:?}");
        let restored = build(&mut p, CELL, 3, 3).unwrap();
        assert!(restored.rebuilt.is_empty());
        assert_eq!(
            initial.netmap(true).unwrap(),
            restored.netmap(true).unwrap()
        );
    }
}

#[test]
fn generated_instances_isolate_pure_calls_and_preserve_ready_direction() {
    let mut p = Project::default();
    for (n, w) in [(1, 1), (3, 3), (5, 2), (1, 1)] {
        let b = build(&mut p, CELL, n, w).unwrap();
        let fresh = build(&mut Project::default(), CELL, n, w).unwrap();
        for target in ["v", "sv", "rtlil", "gates"] {
            assert_eq!(
                b.rtl(target, true, false).unwrap(),
                fresh.rtl(target, true, false).unwrap()
            );
        }
        let mut sim = b.simulation_plan().unwrap().interpreter().unwrap();
        for bits in 0..(1u32 << (w + 4)) {
            let valid = bits & 1;
            let ready = (bits >> 1) & 1;
            let mode = (bits >> 2) & 3;
            let d = bits >> 4;
            let row = Values::from([
                ("a_valid".into(), valid.into()),
                ("a_data".into(), d.into()),
                ("b_ready".into(), ready.into()),
                ("cmd".into(), mode.into()),
            ]);
            let data = match mode {
                0 => d,
                1 => (d + n) % (1 << w),
                _ => 0,
            };
            let ok = valid * u32::from(mode < 3);
            assert_eq!(
                sim.step(&row).unwrap().after,
                Values::from([
                    ("a_ready".into(), ready.into()),
                    ("b_data".into(), data.into()),
                    ("b_valid".into(), ok.into()),
                    ("debug".into(), ((ok << w) | data).into())
                ])
            );
        }
    }
}
