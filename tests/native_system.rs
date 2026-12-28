#![cfg(feature = "experimental-native")]

use std::collections::BTreeMap;
use xdl::{
    compile,
    sim::{Interpreter, Values},
};

#[test]
fn block_fold_checks_spare_code_even_for_a_single_lane() {
    let src = include_str!("../examples/native/BlockFold.xdl");
    for (n, w) in [(1u32, 1u32), (2, 3), (3, 2), (5, 1)] {
        let params = BTreeMap::from([("N".into(), n.into()), ("W".into(), w.into())]);
        let d = compile("BlockFold.xdl", src, &params).unwrap();
        let mut sim = Interpreter::new(&d).unwrap();
        for word in 0..(1u32 << (n * w)) {
            let lanes = (0..n).map(|i| (word >> (i * w)) % (1 << w));
            let results = [
                lanes.clone().min().unwrap(),
                lanes.clone().max().unwrap(),
                lanes.fold(0, |a, b| a ^ b),
                1 << w,
            ];
            for (mode, value) in results.into_iter().enumerate() {
                for (valid, ready) in [(0u32, 0u32), (1, 0), (1, 1), (0, 1)] {
                    let row = Values::from([
                        ("mode".into(), mode.into()),
                        ("src_data".into(), word.into()),
                        ("src_valid".into(), valid.into()),
                        ("dst_ready".into(), ready.into()),
                    ]);
                    let out = sim.step(&row).unwrap().after;
                    assert_eq!(
                        out,
                        Values::from([
                            ("src_ready".into(), ready.into()),
                            ("dst_valid".into(), valid.into()),
                            ("dst_data".into(), (valid * value).into())
                        ]),
                        "N={n}, W={w}, {row:?}"
                    );
                }
            }
        }
    }
}
