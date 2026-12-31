//! Repeated instances share literal nodes only within their own specialization.
use num_bigint::BigUint;
use std::collections::BTreeMap;
use xumi::{ir::Op, project::Project, sim::Values};

#[test]
fn literals_keep_width_and_position_while_state_remains_local() {
    let sources: BTreeMap<String, String> = BTreeMap::from([
        ("cell".into(), "module Cell[W:pos=4](in c:clock,in r:bit,in x:uint[W],out y:uint[W]){
            sync rising(c) reset high(r) {
                reg count:uint[W]=2
                next count=count +% 3
                drive y=count +% x
            }
        }".into()),
        ("root".into(), "module Pair(in c:clock,in r:bit,in x:uint[65],out a:uint[65],out b:uint[65],out z:uint[4]){
            sync rising(c) reset high(r){
                inst left=Cell[W=65](c=c,r=r,x=x)
                inst right=Cell[W=65](c=c,r=r,x=left.y)
                inst short=Cell[W=4](c=c,r=r,x=1)
                drive a=left.y
                drive b=right.y
                drive z=short.y
            }
        }".into()),
    ]);
    for width in [65usize, 257] {
        let files = sources
            .iter()
            .map(|(k, v)| (k.clone(), v.replace("65", &width.to_string())))
            .collect();
        let build = Project::default()
            .build(&files, "root", &Values::new())
            .unwrap();
        let plan = build.simulation_plan().unwrap();
        let literals = |nodes: &[xumi::ir::Node]| {
            nodes
                .iter()
                .filter(|n| matches!(n.op, Op::Const(_)))
                .count()
        };
        let expected: usize = build
            .definitions
            .values()
            .map(|d| literals(&d.design.nodes))
            .sum();
        assert_eq!(literals(&plan.design().nodes), expected);
        let mut sim = plan.interpreter().unwrap();
        let high = BigUint::from(1u32) << (width - 1);
        for (rst, x, count) in [
            (1u32, &high, 2u32),
            (0, &high, 5),
            (0, &high, 8),
            (0, &BigUint::ZERO, 11),
            (0, &high, 14),
        ] {
            let row = Values::from([("r".into(), rst.into()), ("x".into(), x.clone())]);
            let sample = sim.step(&row).unwrap();
            assert_eq!(sample.after["a"], x + count);
            assert_eq!(sample.after["b"], x + 2 * count);
            assert_eq!(sample.after["z"], (count + 1).into());
            if let Some(old) = sample.before {
                assert_eq!(old["b"], x + 2 * (count - 3));
            }
        }
    }
}
