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

#[test]
fn independent_pin_row_and_frame_permutations_preserve_spare_holes() {
    const AXES: &str = "axes=[{offsets=[0,16,32,48,80,96,112,128,64]},{count=2,stride=8},{offsets=[0,4,1,5,2,6,3,7]},{count=64,stride=3219}]";
    let source = PART
        .replace("bits = 9216", "bits = 206016")
        .replace("block_length = 2", "block_length = 3")
        .replace("source = [0,1152]", "source = [0,25752]")
        .replace(
            "start=0, repeat=[8,7,6,5,4,3,2,1,0]",
            &format!("start=496, {AXES}"),
        );
    let desc = compile(&source).unwrap();
    let bank = desc
        .device
        .sites
        .iter()
        .find(|s| s.name == "row_buffer")
        .unwrap();
    assert_eq!(bank.params.len(), 512 * 18);
    for (i, writes) in bank.params.iter().enumerate() {
        let word = i / 18;
        let bit = i % 18;
        let column = [0, 1, 2, 3, 5, 6, 7, 8, 4][bit % 9];
        let row = (word % 2) * 4 + (word / 2) % 4;
        let address = (word / 8) * 3219 + 496 + 16 * column + 8 * (bit / 9) + row;
        assert_eq!(writes, &[2 * address as u32 + 1], "row {word}, bit {bit}");
    }
    let pattern = "start=0, axes=[{offsets=[8,7,6]},{offsets=[0,3,6]},{count=1024,stride=9}]";
    // First coordinate of a slab need not be the lowest physical bit.
    let raw = PART.replace("start=0, repeat=[8,7,6,5,4,3,2,1,0]", pattern);
    assert!(compile(&raw).unwrap_err().contains("out of range"));
    let reversed = raw
        .replace("[8,7,6]", "[2,1,0]")
        .replace("[0,3,6]", "[6,3,0]");
    let a = compile(PART).unwrap();
    let b = compile(&reversed).unwrap();
    assert_eq!(
        a.device.sites.last().unwrap().params,
        b.device.sites.last().unwrap().params
    );
    for (from, to, reason) in [
        ("start=496, ", "", "requires start"),
        ("start=496", "start=496, repeat=[0]", "without offsets"),
        ("start=496", "start=496, offsets=[]", "without offsets"),
        ("stride=8", "stride=0", "duplicate offset"),
        ("stride=8", "stride=16", "duplicate offset"),
        ("stride=3219", "stride=4294967295", "offset overflow"),
        ("stride=3219", "stride=2147483648", "stride overflow"),
        ("start=496", "start=4294967295", "offset overflow"),
        ("count=64", "count=65", "too many coordinates"),
        ("count=64", "count=63", "grid covering"),
        ("count=64", "count=0", "at least two"),
        (AXES, "axes=[]", "grid covering"),
        ("[0,4,1,5,2,6,3,7]", "[]", "at least two"),
    ] {
        let err = compile(&source.replacen(from, to, 1)).unwrap_err();
        assert!(err.contains(reason), "{to}: {err}");
    }
}
