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
        ("lsb", "modbus", [0x37, 0x4b]),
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
    let compact = desc.replace(
        "source=3219},\n    {region=0, address=0x1235, source=6438",
        "source=3219, repeat={count=2}",
    );
    assert_ne!(compact, desc);
    let ranged = compile(&compact).unwrap().device.recipe;
    assert_eq!(ranged, recipe);
    let mut input = vec![0; 9657];
    let (zeros, before, report) = transfer(&input, &recipe, None, [0, 1, 0]);
    assert_eq!(report["rebuilt_records"], 3);
    input[3219] = 1;
    let (image, after, report) = transfer(&input, &ranged, Some(&before), [0, 1, 0]);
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

const SPAN: &str = include_str!("../experiments/stage191/span/device.toml");

#[test]
fn editing_one_midframe_bit_preserves_all_other_packets() {
    const BITS: usize = 1259 * 3904;
    const MID: usize = 629 * 3904 + 241 * 8;
    let recipe = compile(SPAN).unwrap().device.recipe;
    assert_eq!(recipe.frames.len(), 1260);
    for (i, frame) in recipe.frames[1..].iter().enumerate() {
        assert_eq!(frame.source, Some((i * 3904, 488)));
        assert_eq!(frame.reset, i != 0);
        assert_eq!(frame.zero_pad, 4);
        assert!(frame.checksum);
    }
    let mut input = vec![0; BITS];
    input[0] = 1;
    input[BITS - 1] = 1;
    input[MID..MID + 8].copy_from_slice(&[0, 1, 1, 0, 1, 1, 1, 0]);
    let (original, cache, _) = transfer(&input, &recipe, None, [0, 1260, 0]);
    assert_eq!(original.len(), 624470);
    input[MID + 2] = 0;
    let (edited, updated, report) = transfer(&input, &recipe, Some(&cache), [1259, 1, 0]);
    assert_eq!(report["first_rebuilt_frame"], 630);
    assert_eq!(report["changed_payload_frames"], 1);
    assert_eq!(report["rebuilt_bytes"], 2 * 1260 + 494);
    let pos = 6 + 629 * 496;
    assert_eq!(&original[..pos], &edited[..pos]);
    assert_eq!(&original[pos + 496..], &edited[pos + 496..]);
    assert_eq!((original[pos + 243], edited[pos + 243]), (0x6e, 0x4e));
    input[MID + 2] = 1;
    assert_eq!(
        transfer(&input, &recipe, Some(&updated), [1259, 1, 0]).0,
        original
    );
}

fn named_recipe(n: usize, frames: &str) -> Result<Recipe, String> {
    let text = include_str!("../experiments/stage184/description/device.toml")
        .replace("bits = 8", &format!("bits = {n}"))
        .replace("source = [0, 1]", frames);
    compile(&text).map(|desc| desc.device.recipe)
}

#[test]
fn interleaved_record_addresses_and_sources_preserve_wire_order() {
    let data = r#"bank={frame_bytes=3,word_bytes=3,endian="big",padding=1,fields=[{field="address",bytes=1,endian="big"}],records=[{region=5,address=7,source=0,repeat={count=2,address_step=3,stride_bits=48}},{region=5,address=6,source=24,repeat={count=2,address_step=3,stride_bits=48}}]}"#;
    let recipe = named_recipe(96, data).unwrap();
    let mut input = [0; 96];
    for i in [0, 33, 66, 95] {
        input[i] = 1;
    }
    // Three-byte words, most significant byte and bit first. No padding
    // between the two spans, even though the next physical address is lower.
    assert_eq!(
        encode(&input, &recipe).unwrap(),
        [7, 0, 0, 128, 10, 32, 0, 0, 6, 0, 64, 0, 9, 1, 0, 0, 0, 0, 0]
    );
}

#[test]
fn record_ranges_reject_invalid_endpoints_before_allocation() {
    let bank = r#"bank={frame_bytes=1,word_bytes=1,endian="little",padding=0,fields=[{field="address",bytes=1,endian="big"}],records=[{region=1,address=5,source=0,repeat={count=3}},{region=1,address=4,source=24}]}"#;
    let overflow = format!("count=3,stride_bits={}", usize::MAX / 2);
    for (from, to, fault) in [
        ("count=3", "count=0", "positive"),
        ("count=3", "count=3,address_step=0", "address_step"),
        ("count=3", "count=3,step=1", "step"),
        ("count=3", "count=3,stride_bits=0", "positive"),
        ("count=3", &overflow, "source address overflow"),
        ("count=3", "count=5", "source end 40"),
        ("count=3", "count=2", "unreferenced configuration bit at 16"),
        ("address=5", "address=4294967294", "frame address overflow"),
        ("address=5", "address=254", "does not fit"),
        ("address=4", "address=7", "duplicate frame address"),
    ] {
        let err = named_recipe(32, &bank.replace(from, to)).unwrap_err();
        assert!(err.contains(fault), "{to}: {err}");
    }
    let many = bank
        .replace("count=3", "count=3000000,stride_bits=1")
        .replace(
            "address=4,source=24",
            "address=4,source=24,repeat={count=3000000,stride_bits=1}",
        );
    let error = named_recipe(3000040, &many).unwrap_err();
    assert!(
        error.contains("bank.records[1].repeat: frame expansion budget"),
        "{error}"
    );
    assert!(named_recipe(32, bank).is_ok());
}

#[test]
fn source_stride_uses_bits_and_does_not_skip_coverage_or_crc_dependencies() {
    let span = "source=[0,1],repeat={count=3,stride_bits=17}";
    let segments = format!("{span}}},{{source=[8,1],repeat={{count=3,stride_bits=17}}");
    let missing = named_recipe(50, &segments).unwrap_err();
    assert!(
        missing.contains("unreferenced configuration bit at 16"),
        "{missing}"
    );
    let full = format!("{segments}}},{{source=[9,1]}},{{source=[26,1]");
    let recipe = named_recipe(50, &full).unwrap();
    let explicit = named_recipe(50, "source=[0,1]},{source=[17,1]},{source=[34,1]},{source=[8,1]},{source=[25,1]},{source=[42,1]},{source=[9,1]},{source=[26,1]").unwrap();
    assert_eq!(recipe, explicit);
    let mut input = vec![0; 50];
    for i in [0, 16, 33, 49] {
        input[i] = 1;
    }
    let (base, prior, _) = transfer(&input, &recipe, None, [0, 8, 0]);
    assert_eq!(base, [128, 0, 0, 0, 0, 1, 1, 1]);
    input[17] = 1;
    let (edited, _, report) = transfer(&input, &recipe, Some(&prior), [7, 1, 0]);
    assert_eq!(edited, [128, 128, 0, 0, 0, 1, 1, 1]);
    assert_eq!(report["first_rebuilt_frame"], 1);

    // Checksum outside the span must see every packet, including cache hits.
    let split = named_recipe(72, "source=[0,3],repeat={count=3}},{checksum=true").unwrap();
    let mut ascii = bits(b"123456789");
    for byte in ascii.chunks_mut(8) {
        byte.reverse();
    }
    let (image, cache, _) = transfer(&ascii, &split, None, [0, 4, 0]);
    assert_eq!(image, b"123456789\x29\xb1".as_slice());
    ascii[25] ^= 1;
    let (changed, _, report) = transfer(&ascii, &split, Some(&cache), [2, 2, 0]);
    assert_eq!(report["replayed_crc_frames"], 1);
    assert_eq!(report["changed_crc_frames"], 1);
    assert_ne!(&changed[9..], &image[9..]);
}

#[test]
fn source_spans_reject_bad_or_unbounded_ranges_before_expansion() {
    for (bits, body, reason) in [
        (16, "data=[0],repeat={count=2}", "expected a source"),
        (16, "source=[0,1],repeat={count=0}", "positive"),
        (
            16,
            "source=[0,1],repeat={count=2,stride_bits=0}",
            "positive",
        ),
        (16, "source=[0,0],repeat={count=2}", "positive"),
        (
            16,
            "source=[0,1],repeat={count=2,stride_bits=9}",
            "source end 17",
        ),
        (16, "source=[0,1],repeat={count=2,step=8}", "step"),
        (16, "source=[0,1],repeat={count=2},resett=true", "resett"),
        (16, "source=[0,1],repeat={count=2},when=[0,1]", "zero_reset"),
        (16, "source=[0,1],repeat={count=2},trim=true", "zero_reset"),
        (
            300000,
            "source=[0,1],repeat={count=262146,stride_bits=1}",
            "expansion budget",
        ),
        (
            20000,
            "source=[0,1250],repeat={count=10000,stride_bits=1}",
            "scan budget",
        ),
        (
            4096,
            "source=[0,256],repeat={count=2},length=1",
            "cannot encode 256 bytes",
        ),
    ] {
        let err = named_recipe(bits, body).unwrap_err();
        assert!(err.contains(reason), "{body}: {err}");
    }
    let stride = 1u64 << (usize::BITS - 2);
    let huge = format!("source=[0,1],repeat={{count=5,stride_bits={stride}}}");
    assert!(named_recipe(16, &huge).unwrap_err().contains("overflow"));
    let invalid = SPAN.replace("count=1258", "count=1259");
    let err = compile(&invalid).unwrap_err();
    assert!(err.contains("line 20: recipe.frames[2].repeat"), "{err}");
    assert!(compile(SPAN).is_ok());
}
