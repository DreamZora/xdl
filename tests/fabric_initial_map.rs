//! A repeating bit permutation applies to the entire logical initialization
//! stream. Neither a byte nor a RAM word starts a new group.
use xumi::fabric::description::compile;

const PART: &str = include_str!("../experiments/stage191/initialization/device.toml");

#[test]
fn repeated_offsets_match_explicit_assignments_even_across_word_boundaries() {
    let map = |pattern: &str| {
        let raw = PART.replace("start=0, repeat=[8,7,6,5,4,3,2,1,0]", pattern);
        let desc = compile(&raw).unwrap();
        desc.device
            .sites
            .into_iter()
            .find(|site| site.name == "row_buffer")
            .unwrap()
            .params
    };
    let three = map("start=0, repeat=[1,2,0], invert=true");
    assert_eq!(
        &three[..6],
        &[vec![2], vec![4], vec![0], vec![8], vec![10], vec![6]]
    );
    // Group two straddles the boundary between 18-bit words.
    let across = map("start=0, repeat=[3,0,1,2]");
    assert_eq!(&across[16..20], &[vec![39], vec![33], vec![35], vec![37]]);
    let offsets: Vec<_> = (0..9216).map(|i| 4 * (i / 4) + (i + 3) % 4).collect();
    assert_eq!(across, map(&format!("offsets={offsets:?}")));
    assert_eq!(map("start=0"), map("start=0, repeat=[0]"));
}
