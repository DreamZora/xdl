use serde_json::{json, Value};
use xumi::fabric::{
    description::compile,
    encode::{encode, encode_incremental, FrameCache, Recipe},
};

fn transfer(
    bits: &[u8],
    recipe: &Recipe,
    old: Option<&FrameCache>,
    counts: [usize; 3],
) -> (Vec<u8>, FrameCache, Value) {
    let (image, cache, report) = encode_incremental(bits, recipe, old).unwrap();
    assert_eq!(image, encode(bits, recipe).unwrap());
    let counts_seen = ["reused_frames", "rebuilt_frames", "skipped_frames"]
        .map(|key| report[key].as_u64().unwrap() as usize);
    assert_eq!(counts_seen, counts, "{report}");
    assert_eq!(report["frames"], recipe.frames.len());
    assert_eq!(
        report["reused_bytes"].as_u64().unwrap() + report["rebuilt_bytes"].as_u64().unwrap(),
        image.len() as u64
    );
    (image, cache, report)
}

fn rejected(bits: &[u8], recipe: &Recipe, old: &FrameCache, reason: &str) {
    let error = encode_incremental(bits, recipe, Some(old)).unwrap_err();
    assert_eq!(error, encode(bits, recipe).unwrap_err());
    assert!(error.contains(reason), "{error}");
}

fn bits(bytes: &[u8]) -> Vec<u8> {
    bytes
        .iter()
        .flat_map(|byte| (0..8).map(move |i| (byte >> i) & 1))
        .collect()
}

#[test]
fn unmodified_packets_still_propagate_crc_until_a_reset() {
    for (order, crc, expected) in [
        ("msb", "ccitt_false", [0x29, 0xb1]),
        ("lsb", "x25", [0x6e, 0x90]),
    ] {
        let recipe = serde_json::from_value(json!({
            "order":order, "crc":crc, "frames":[
                {"source":[0,3]},
                {"source":[24,3]},
                {"source":[48,3],"checksum":true},
                {"reset":true,"prefix":[51]}
            ]
        }))
        .unwrap();
        let mut input = bits(b"123456789");
        if order == "msb" {
            for byte in input.as_chunks_mut::<8>().0 {
                byte.reverse();
            }
        }
        let (original, before, report) = transfer(&input, &recipe, None, [0, 4, 0]);
        assert_eq!(report["invalidated"], "cold");
        assert_eq!(&original[..9], b"123456789");
        assert_eq!(&original[9..11], &expected);
        input[0] ^= 1;
        let (edited, after, report) = transfer(&input, &recipe, Some(&before), [2, 2, 0]);
        assert_eq!(report["replayed_crc_frames"], 1);
        assert_eq!(report["changed_crc_frames"], 1);
        assert_eq!(report["changed_payload_frames"], 1);
        assert_eq!(report["reused_bytes"], 4);
        assert_ne!(&edited[9..11], &expected);
        transfer(&input, &recipe, Some(&after), [4, 0, 0]);
        input[0] ^= 1;
        let (recovered, _, _) = transfer(&input, &recipe, Some(&after), [2, 2, 0]);
        assert_eq!(recovered, original);
    }
}

#[test]
fn predicates_gate_resets_and_trimming_changes_the_header_checksum() {
    let recipe = serde_json::from_value(json!({
        "order":"lsb", "crc":"x25", "frames":[
            {"source":[0,1]},
            {"when":[0,1],"reset":true,"prefix":[217],"length":1,"header_checksum":true,
             "source":[8,2],"trim":true,"checksum":true},
            {"source":[24,1],"checksum":true}
        ]
    }))
    .unwrap();
    let off = bits(&[2, 0, 0, 32]);
    let (initial, inactive, _) = transfer(&off, &recipe, None, [0, 2, 1]);
    assert_eq!(&initial[..2], &[2, 32]);
    rejected(
        &bits(&[2, 1, 0, 32]),
        &recipe,
        &inactive,
        "omitted nonzero source bit at 8",
    );
    transfer(&off, &recipe, Some(&inactive), [2, 0, 1]);
    let (short, active, report) =
        transfer(&bits(&[1, 16, 0, 32]), &recipe, Some(&inactive), [0, 3, 0]);
    assert_eq!(report["newly_enabled_frames"], 1);
    assert_eq!(&short[..9], &[1, 0xd9, 1, 0xed, 0x96, 0x10, 0x4d, 0xd6, 32]);
    // Appending a complete X25 check word leaves a fixed residue. The
    // following packet must be reusable even though it moved by one byte.
    let (long, changed, report) =
        transfer(&bits(&[1, 16, 18, 32]), &recipe, Some(&active), [2, 1, 0]);
    assert_eq!(report["first_rebuilt_frame"], 1);
    assert_eq!(&long[5..7], &[16, 18]);
    assert_eq!(long[2], 2);
    assert_ne!(&short[3..5], &long[3..5]);
    assert_eq!(&short[8..], &long[9..]);
    let (restored, _, _) = transfer(&off, &recipe, Some(&changed), [0, 2, 1]);
    assert_eq!(restored, initial);
}

#[test]
fn a_changed_record_not_its_byte_neighbors_rebuilds_ecc() {
    let desc = include_str!("../experiments/stage191/device.toml");
    let recipe = compile(desc).unwrap().device.recipe;
    let mut input = vec![0; 9657];
    let (zeros, before, report) = transfer(&input, &recipe, None, [0, 1, 0]);
    assert_eq!(report["rebuilt_records"], 3);
    input[3219] = 1;
    let (image, after, report) = transfer(&input, &recipe, Some(&before), [0, 1, 0]);
    assert_eq!(report["reused_records"], 2);
    assert_eq!(report["rebuilt_records"], 1);
    assert_eq!(&image[7..11], &1u32.to_be_bytes());
    assert_eq!(&image[207..211], &0x320u32.to_be_bytes());
    assert_eq!(&image[411..2845], &zeros[411..2845]);
    assert_ne!(&image[2845..], &zeros[2845..]);
    let (_, _, hit) = transfer(&input, &recipe, Some(&after), [1, 0, 0]);
    assert_eq!(hit["reused_records"], 3);
    let changed = compile(&desc.replace("address=0x1234", "address=0x1230"))
        .unwrap()
        .device
        .recipe;
    let (_, _, miss) = transfer(&input, &changed, Some(&after), [0, 1, 0]);
    assert_eq!(miss["invalidated"], "recipe");
    assert_eq!(miss["rebuilt_records"], 3);
    input[3219] = 0;
    assert_eq!(transfer(&input, &recipe, Some(&after), [0, 1, 0]).0, zeros);
}

#[test]
fn cache_never_suppresses_coverage_errors_or_commits_a_failed_length() {
    let mut recipe: Recipe = serde_json::from_value(json!({
        "order":"lsb", "crc":"x25", "frames":[
            {"prefix":[45],"source":[0,256],"trim":true,"length":1}
        ]
    }))
    .unwrap();
    let mut input = vec![0; 2048];
    let (image, old, _) = transfer(&input, &recipe, None, [0, 1, 0]);
    assert_eq!(image, [45, 0]);
    input[2047] = 1;
    rejected(&input, &recipe, &old, "cannot encode 256 bytes");
    input[2047] = 2;
    rejected(
        &input,
        &recipe,
        &old,
        "non-binary configuration bit at 2047",
    );
    input[2047] = 0;
    rejected(&input[..2047], &recipe, &old, "invalid configuration range");
    rejected(
        &[0; 2049],
        &recipe,
        &old,
        "unreferenced configuration bit at 2048",
    );
    transfer(&input, &recipe, Some(&old), [1, 0, 0]);
    recipe.frames[0].prefix[0] = 46;
    let (changed, _, report) = transfer(&input, &recipe, Some(&old), [0, 1, 0]);
    assert_eq!(report["invalidated"], "recipe");
    assert_eq!(changed, [46, 0]);
    input[0] = 1;
    let (_, first, _) = transfer(&input, &recipe, None, [0, 1, 0]);
    recipe.order = xumi::fabric::encode::Order::Msb;
    let (reversed, second, _) = transfer(&input, &recipe, Some(&first), [0, 1, 0]);
    assert_eq!(reversed, [46, 1, 128]);
    recipe.crc = xumi::fabric::encode::Crc::CcittFalse;
    let (_, _, miss) = transfer(&input, &recipe, Some(&second), [0, 1, 0]);
    assert_eq!(miss["invalidated"], "recipe");
}

#[test]
fn outer_checksums_follow_hits_skips_and_crc_replay() {
    let mut recipe: Recipe = serde_json::from_value(json!({
        "order":"lsb", "crc":"umts","block_length":2,
        "header":[{"crc32_mpeg2":"blocks"},{"crc32_mpeg2":"transfer"}],
        "frames":[
            {"source":[0,1]},
            {"when":[0,1],"data":[27]},
            {"data":[99],"zero_pad":2},
            {"source":[8,1],"checksum":true,"zero_pad":4},
            {"reset":true,"source":[16,1],"checksum":true}
        ]
    }))
    .unwrap();
    let off = bits(&[2, 3, 7]);
    let (base, cold, _) = transfer(&off, &recipe, None, [0, 4, 1]);
    assert_eq!(&base[64..74], &[0, 8, 2, 0, 24, 99, 0, 0, 0, 56]);
    let (hit, _, report) = transfer(&off, &recipe, Some(&cold), [4, 0, 1]);
    assert_eq!(hit, base);
    assert_eq!(report["rebuilt_bytes"], 64 + 4 * 2);
    let on = bits(&[1, 3, 7]);
    let (edited, warm, report) = transfer(&on, &recipe, Some(&cold), [2, 3, 0]);
    assert_eq!(report["newly_enabled_frames"], 1);
    assert_eq!(report["replayed_crc_frames"], 1);
    assert_eq!(report["changed_crc_frames"], 1);
    assert_ne!(&edited[..32], &base[..32]);
    assert_ne!(&edited[32..64], &base[32..64]);
    assert_eq!(&edited[edited.len() - 5..], &base[base.len() - 5..]);
    assert_eq!(transfer(&off, &recipe, Some(&warm), [2, 2, 1]).0, base);

    recipe.header.reverse();
    let (swapped, _, report) = transfer(&on, &recipe, Some(&warm), [0, 5, 0]);
    assert_eq!(report["invalidated"], "recipe");
    assert_eq!(&swapped[32..64], &edited[..32]);
    assert_eq!(&swapped[..32], &edited[32..64]);
}

#[test]
fn failed_block_overflow_does_not_poison_cached_packet_or_header() {
    let recipe = serde_json::from_value(json!({
        "order":"lsb","crc":"umts","block_length":1,
        "header":[{"text":"tag"},{"crc32_mpeg2":"transfer"}],
        "frames":[{"source":[0,32],"trim":true}]
    }))
    .unwrap();
    let mut input = [0; 256];
    input[0] = 1;
    let (image, old, _) = transfer(&input, &recipe, None, [0, 1, 0]);
    input[255] = 1;
    rejected(&input, &recipe, &old, "256 bits");
    input[255] = 0;
    assert_eq!(transfer(&input, &recipe, Some(&old), [1, 0, 0]).0, image);
}
