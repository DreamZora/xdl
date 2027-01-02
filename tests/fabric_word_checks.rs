use serde_json::{json, Value};
use xumi::fabric::{
    description::compile,
    encode::{decode, encode, encode_incremental, Recipe},
};

fn recipe(options: Value) -> Recipe {
    let mut bank = json!({
        "frame_bytes":8, "word_bytes":4, "endian":"big", "padding":1,
        "records":[{"region":0,"address":9,"source":0},{"region":0,"address":10,"source":64}]
    });
    bank.as_object_mut()
        .unwrap()
        .extend(options.as_object().unwrap().clone());
    serde_json::from_value(json!({
        "order":"lsb","crc":"x25","frames":[{"prefix":[0xa1],"bank":bank,"suffix":[0x20]}]
    }))
    .unwrap()
}

fn transfer(recipe: &Recipe, expected: &[u8]) {
    let mut bits = [0u8; 128];
    bits[0] = 1;
    bits[63] = 1;
    bits[126] = 1;
    let mut device = compile(include_str!(
        "../experiments/stage184/description/device.toml"
    ))
    .unwrap()
    .device;
    device.bits = 128;
    device.recipe = recipe.clone();
    let (image, before, _) = encode_incremental(&bits, recipe, None).unwrap();
    assert_eq!(image, expected);
    assert_eq!(image, encode(&bits, recipe).unwrap());
    let observed = decode(&device, &image).unwrap();
    for bit in 0..128 {
        assert_eq!(observed.bit(bit), Some(bits[bit as usize] != 0));
        assert!(observed.sent(bit));
    }
    for i in 0..image.len() {
        let mut bad = image.clone();
        bad[i] ^= 0x80;
        assert!(
            decode(&device, &bad).is_err(),
            "unexpected canonical change at {i}"
        );
    }
    bits[65] = 1;
    let (changed, after, stats) = encode_incremental(&bits, recipe, Some(&before)).unwrap();
    assert_eq!(stats["reused_records"], 1);
    assert_eq!(stats["rebuilt_records"], 1);
    assert_ne!(image, changed);
    assert_eq!(changed, encode(&bits, recipe).unwrap());
    assert_eq!(decode(&device, &changed).unwrap().bit(65), Some(true));
    bits[65] = 0;
    assert_eq!(
        encode_incremental(&bits, recipe, Some(&after)).unwrap().0,
        image
    );
}

fn tagged() -> Value {
    json!({"tagged_words":{
        "tag_shift":12,"tag_bits":3, "setup":[{"command":0x9100,"value":0x0818_3011u32}],
        "port":0x7020,"count_prefix":0xb0000000u32,"count_bits":28,"crc32c_header":0xcd
    }})
}

#[test]
fn tags_are_sliced_from_commands_and_the_count_includes_padding() {
    for width in [3, 5] {
        let mut options = tagged();
        options["tagged_words"]["tag_bits"] = json!(width);
        let mut expected = vec![0xa1];
        let mut state = 0u32;
        let mut feed = |word: u32, tag: u32| {
            let data = u64::from(word) | (u64::from(tag) << 32);
            for i in 0..32 + width {
                let feedback = (state ^ (data >> i) as u32) & 1;
                state >>= 1;
                if feedback == 1 {
                    state ^= 0x82f63b78;
                }
            }
        };
        feed(0x0818_3011, 9);
        for word in [0x9100u32, 0x0818_3011, 0x7020, 0xb0000006] {
            expected.extend(word.to_be_bytes());
        }
        for word in [1u32, 1 << 31, 0, 1 << 30, 0, 0] {
            expected.extend(word.to_be_bytes());
            feed(word, 7);
        }
        expected.extend(0xcdu32.to_be_bytes());
        expected.extend(state.to_be_bytes());
        expected.push(0x20);
        transfer(&recipe(options), &expected);
    }
}

#[test]
fn planes_use_numeric_words_while_the_outer_check_uses_sent_bytes() {
    let checks = json!({"record_checks":{
        "prefix_bytes":3,"first":[1,2],"last":[3],"gap_bytes":2,"crc16_modbus":true,
        "plane_crc32":{"polynomial":0x04c11db7,"initial":1,"zero_ranges":[[10,10]]}
    }});
    let mut expected = vec![0xa1];
    for (marker, a, b, active) in [
        ([1, 2, 0], 1u32, 1u32 << 31, true),
        ([3, 0, 0], 0, 1 << 30, false),
    ] {
        let mut row = marker.to_vec();
        row.extend(a.to_be_bytes());
        row.extend(b.to_be_bytes());
        let mut crc = 1u32;
        for bit in (0..32).rev() {
            for word in [a, b] {
                let mix = ((word >> bit) ^ (crc >> 31)) & 1;
                crc <<= 1;
                if mix != 0 {
                    crc ^= 0x04c11db7;
                }
            }
        }
        row.extend(if active { crc } else { 0 }.to_be_bytes());
        row.extend([0, 0]);
        let mut outer = 0xffffu16;
        for &byte in &row {
            outer ^= byte as u16;
            for _ in 0..8 {
                outer = if outer & 1 == 1 {
                    (outer >> 1) ^ 0xa001
                } else {
                    outer >> 1
                };
            }
        }
        row.extend(outer.to_le_bytes());
        expected.extend(row);
    }
    expected.extend([0; 8]);
    expected.push(0x20);
    transfer(&recipe(checks), &expected);
}

#[test]
fn malformed_transfer_is_rejected_before_publication_and_cache_is_reusable() {
    let good = recipe(tagged());
    let (original, old, _) = encode_incremental(&[0; 128], &good, None).unwrap();
    for (key, bad, reason) in [
        ("tag_shift", 31, "tag must fit"),
        ("tag_bits", 0, "tag must fit"),
        ("count_bits", 29, "overlapping count"),
        ("count_bits", 2, "6 words do not fit"),
    ] {
        let mut options = tagged();
        options["tagged_words"][key] = json!(bad);
        let err = encode_incremental(&[0; 128], &recipe(options), Some(&old)).unwrap_err();
        assert!(err.contains(reason), "{err}");
    }
    let mut single = tagged();
    single["word_bytes"] = json!(2);
    assert!(encode(&[0; 128], &recipe(single))
        .unwrap_err()
        .contains("32-bit"));
    for ranges in [json!([[9, 10], [10, 12]]), json!([[10, 9]])] {
        let bad = recipe(json!({"record_checks":{"prefix_bytes":0,
            "plane_crc32":{"initial":1,"polynomial":3,"zero_ranges":ranges}}}));
        assert!(encode(&[0; 128], &bad).unwrap_err().contains("zero_ranges"));
    }
    assert_eq!(
        encode_incremental(&[0; 128], &good, Some(&old)).unwrap().0,
        original
    );
}
