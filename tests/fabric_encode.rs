use serde_json::{json, Value};
use xumi::fabric::encode::{encode, Order, Recipe};

fn parse(value: Value) -> Recipe {
    serde_json::from_value(value).unwrap()
}

fn msb(frames: Value) -> Recipe {
    parse(json!({"crc":"ccitt_false", "order":"msb", "frames":frames}))
}

fn bits(bytes: &[u8]) -> Vec<u8> {
    bytes
        .iter()
        .flat_map(|&byte| (0..8).rev().map(move |i| byte >> i & 1))
        .collect()
}

#[test]
fn continuous_crc_starts_after_sync_and_tracks_changes_between_frames() {
    let recipe = msb(json!([
        {"prefix":[170, 85]},
        {"reset":true, "source":[0,4]},
        {"source":[32,5], "checksum":true, "suffix":[255]}
    ]));
    let mut config = bits(b"123456789");
    let expected: &[u8] = b"\xaa\x55123456789\x29\xb1\xff";
    assert_eq!(encode(&config, &recipe).unwrap(), expected);
    let mut reversed = recipe.clone();
    reversed.order = Order::Lsb;
    assert_eq!(encode(&config, &reversed).unwrap()[2], b'1'.reverse_bits());
    config[32] ^= 1;
    let edited = encode(&config, &recipe).unwrap();
    assert_eq!(edited[6], b'5' ^ 0x80);
    assert_ne!(&edited[11..13], &expected[11..13]);
    config[32] ^= 1;
    assert_eq!(encode(&config, &recipe).unwrap(), expected);
}

#[test]
fn reflected_crc_chains_the_header_check_word_into_the_payload() {
    let recipe = parse(json!({
        "crc":"x25", "order":"lsb",
        "frames":[
            {"reset":true, "prefix":[217], "length":1, "header_checksum":true,
             "source":[0,1], "checksum":true, "suffix":[0,0,0,0,51,0,0,0,0]},
            {"reset":true, "source":[8,9], "checksum":true}
        ]
    }));
    let mut config = bits(b"\x10123456789");
    for byte in config.as_chunks_mut::<8>().0 {
        byte.reverse();
    }
    let image = encode(&config, &recipe).unwrap();
    assert_eq!(&image[..7], &[0xd9, 1, 0xed, 0x96, 0x10, 0x4d, 0xd6]);
    assert_eq!(&image[7..16], &[0, 0, 0, 0, 51, 0, 0, 0, 0]);
    assert_eq!(&image[16..], b"123456789\x6e\x90");
}

#[test]
fn modbus_commands_use_independent_checks_without_configuration_addresses() {
    use xumi::fabric::{description::compile, encode::decode};

    let text = include_str!("../experiments/stage184/description/device.toml")
        .replace("ccitt_false", "modbus")
        .replace(
            "frames = [{source = [0, 1]}]",
            r#"frames = [
                {source=[0,1], checksum=true},
                {reset=true, data=[0xec,0x64], zero_pad=188},
                {checksum=true},
                {reset=true, data=[0xae,0xfb,0,0,0,0,0,0,0,0], checksum=true},
            ]"#,
        );
    let device = compile(&text).unwrap().device;
    let input = bits(&[0x6e]);
    let image = encode(&input, &device.recipe).unwrap();
    let mut expected = vec![0x6eu8, 0x3e, 0xac, 0xec, 0x64];
    expected.extend([0; 188]);
    expected.extend([0x5d, 0x01, 0xae, 0xfb]);
    expected.extend([0; 8]);
    expected.extend([0x60, 0x44]);
    assert_eq!(image, expected);

    for (start, check) in [(0, 1), (3, 193), (195, 205)] {
        let mut bad = image.clone();
        bad[start] ^= 1;
        assert!(decode(&device, &bad).is_err());
        bad[start] ^= 1;
        bad.swap(check, check + 1);
        let error = decode(&device, &bad).unwrap_err();
        assert!(error.ends_with(&format!("at byte {check}")), "{error}");
    }
    assert!(decode(&device, &image[..image.len() - 1]).is_err());
    let restored = decode(&device, &image).unwrap();
    for (i, &v) in input.iter().enumerate() {
        assert!(restored.sent(i as u32));
        assert_eq!(restored.bit(i as u32), Some(v != 0));
    }
}

#[test]
fn modbus_payload_inherits_the_zero_residue_after_a_header_check() {
    let recipe = parse(json!({
        "order":"msb", "crc":"modbus", "frames":[{
            "prefix": b"123456789", "header_checksum":true, "source":[0,1], "checksum":true
        }]
    }));
    assert_eq!(
        encode(&bits(&[0x6e]), &recipe).unwrap(),
        b"123456789\x37\x4b\x6e\x81\xec"
    );
}

#[test]
fn omit_unused_coordinates_and_trim_only_trailing_zeros() {
    let recipe = msb(json!([
        {"when":[0,24], "prefix":[1,2]},
        {"when":[0,24], "prefix":[3], "data":[0,0], "source":[0,3], "length":1, "trim":true},
        {"source":[24,1], "checksum":true}
    ]));
    let config = bits(&[0, 0x81, 0, 42]);
    let image = encode(&config, &recipe).unwrap();
    assert_eq!(&image[..9], &[1, 2, 3, 4, 0, 0, 0, 0x81, 42]);
    let skipped = encode(&bits(&[0, 0, 0, 42]), &recipe).unwrap();
    let expected = encode(
        &bits(&[42]),
        &msb(json!([{"source":[0,1], "checksum":true}])),
    )
    .unwrap();
    assert_eq!(skipped, expected);
}

#[test]
fn a_frame_condition_does_not_transmit_the_selected_bits() {
    let missing = msb(json!([{"when":[0,8]}, {"source":[8,1]}]));
    for byte in [0, 0x80] {
        assert_eq!(
            encode(&bits(&[byte, 42]), &missing).unwrap_err(),
            "unreferenced configuration bit at 0"
        );
    }

    let fixed = msb(json!([{"when":[0,8],"source":[0,1]}, {"source":[8,1]}]));
    assert_eq!(encode(&bits(&[0, 42]), &fixed).unwrap(), [42]);
    assert_eq!(encode(&bits(&[0x80, 42]), &fixed).unwrap(), [0x80, 42]);
}

#[test]
fn lengths_are_byte_counts_without_truncation() {
    let recipe = |n, len| msb(json!([{"length":len, "source":[0,n]}]));
    assert_eq!(encode(&[1; 255 * 8], &recipe(255, 1)).unwrap()[0], 255);
    assert!(encode(&[1; 256 * 8], &recipe(256, 1))
        .unwrap_err()
        .contains("256 bytes"));
    assert_eq!(
        &encode(&[1; 256 * 8], &recipe(256, 2)).unwrap()[..2],
        &[1, 0]
    );
}

#[test]
fn reject_missing_and_invalid_sources_even_in_disabled_records() {
    let mut config = bits(&[0, 128]);
    for (frames, message) in [
        (json!([{"data":[10]}]), "unreferenced"),
        (
            json!([{"source":[0,1]}]),
            "unreferenced configuration bit at 8",
        ),
        (
            json!([{"source":[0,1]}, {"source":[8,1], "when":[0,8]}]),
            "omitted nonzero",
        ),
        (
            json!([{"source":[0,2]}, {"when":[0,1], "source":[9,1]}]),
            "invalid configuration range",
        ),
        (json!([{"source":[0,usize::MAX]}]), "overflow"),
        (
            json!([{"source":[usize::MAX,1]}]),
            "invalid configuration range",
        ),
        (json!([{"data":vec![0;257], "source":[0,2]}]), "fixed bytes"),
        (json!([{"source":[0,2],"length":3}]), "length field"),
        (
            json!([{"when":[0,16],"data":[0]}]),
            "unreferenced configuration bit at 0",
        ),
    ] {
        let reason = encode(&config, &msb(frames)).unwrap_err();
        assert!(reason.contains(message), "{reason}");
    }
    let inactive = msb(json!([{"when":[0,16],"source":[0,2]}]));
    assert_eq!(
        encode(&[0; 16], &inactive).unwrap_err(),
        "no active configuration payload"
    );
    assert!(serde_json::from_value::<Recipe>(json!({
        "order":"msb", "crc":"ccitt_false", "frames":[{"source":[0,2], "execute":"tool"}]
    }))
    .is_err());
    let recipe = msb(json!([{"source":[0,2]}]));
    config[1] = 2;
    assert!(encode(&config, &recipe).unwrap_err().contains("non-binary"));
    config[1] = 0;
    assert_eq!(encode(&config, &recipe).unwrap(), [0, 128]);
}

#[test]
fn raw_recipes_keep_their_serialized_form_and_byte_order() {
    use xumi::fabric::encode::{Crc, Frame};
    let recipe = Recipe::new(
        Order::Msb,
        Crc::CcittFalse,
        vec![Frame {
            source: Some((0, 1)),
            ..Frame::default()
        }],
    );
    let original = r#"{"order":"msb","crc":"ccitt_false","frames":[{"when":null,"reset":false,"prefix":[],"length":0,"header_checksum":false,"data":[],"source":[0,1],"trim":false,"checksum":false,"suffix":[]}]}"#;
    assert_eq!(serde_json::to_string(&recipe).unwrap(), original);
    assert_eq!(serde_json::from_str::<Recipe>(original).unwrap(), recipe);
    assert_eq!(encode(&bits(&[0x6e]), &recipe).unwrap(), [0x6e]);
}

#[test]
fn block_lengths_are_excluded_from_local_crc_and_only_one_file_checksum() {
    let input = bits(b"123456789");
    let mut recipe = parse(json!({
        "order":"msb","crc":"umts","block_length":2,
        "header":[{"crc32_mpeg2":"blocks"}],
        "frames":[{"source":[0,4]}, {"source":[32,5]}]
    }));
    let image = encode(&input, &recipe).unwrap();
    let from_catalogue: Vec<_> = (0..32)
        .map(|i| b'0' + ((0x0376_e6e7u32 >> i) & 1) as u8)
        .collect();
    assert_eq!(&image[..32], from_catalogue.as_slice());
    assert_eq!(&image[32..], b"\x00\x201234\x00\x2856789");

    recipe.header.clear();
    recipe.frames[1].checksum = true;
    assert_eq!(
        encode(&input, &recipe).unwrap(),
        b"\x00\x201234\x00\x3856789\xfe\xe8"
    );
    recipe.block_length = None;
    recipe.frames[0].prefix = vec![0xab];
    recipe.frames[1].reset = true;
    recipe.frames[1].source = Some((0, 9));
    assert_eq!(
        encode(&input, &recipe).unwrap(),
        b"\xab1234123456789\xfe\xe8"
    );
}

#[test]
fn count_all_packet_fields_without_truncating_lengths_or_expanding_unbounded_padding() {
    let mut recipe = parse(json!({
        "order":"msb","crc":"ccitt_false","block_length":1,
        "frames":[{"prefix":[255],"length":1,"source":[0,1],
                   "suffix":[1],"zero_pad":27}]
    }));
    let bytes = encode(&[1; 8], &recipe).unwrap();
    assert_eq!(&bytes[..5], &[248, 255, 1, 255, 1]);
    assert_eq!(bytes.len(), 32);
    recipe.frames[0].zero_pad = 28;
    let bad = |recipe: &Recipe, cause: &str| {
        let message = encode(&[1; 8], recipe).unwrap_err();
        assert!(message.contains(cause), "{message}");
    };
    bad(&recipe, "256 bits");
    recipe.frames[0].zero_pad = usize::MAX;
    bad(&recipe, "overflow");
    recipe.frames[0].zero_pad = 8192;
    bad(&recipe, "budget");
    recipe.frames[0].zero_pad = 0;
    for width in [0, 9] {
        recipe.block_length = Some(width);
        bad(&recipe, "block_length");
    }
}

#[test]
fn a_header_cannot_mask_an_empty_image_or_smuggle_an_unknown_field() {
    let mut data = json!({
        "order":"msb", "crc":"x25", "block_length":2, "header":[{"text":"tag"}],
        "frames":[{"trim":true,"source":[0,1]}]
    });
    assert_eq!(
        encode(&[0; 8], &parse(data.clone())).unwrap_err(),
        "no active configuration payload"
    );
    for header in [
        json!({"text":"tag","crc32_mpeg2":"blocks"}),
        json!({"text":"tag","command":"run"}),
        json!({"crc32_mpeg2":"unknown"}),
    ] {
        data["header"][0] = header;
        assert!(serde_json::from_value::<Recipe>(data.clone()).is_err());
    }
    data["header"][0] = json!({"text":"a".repeat(4097)});
    assert!(encode(&[1; 8], &parse(data)).unwrap_err().contains("4096"));
}

#[test]
fn image_only_readback_rejects_ambiguous_packets_and_conflicting_copies() {
    use xumi::fabric::{description::compile, encode::decode};
    let mut device = compile(include_str!(
        "../experiments/stage184/description/device.toml"
    ))
    .unwrap()
    .device;
    device.bits = 16;
    device.recipe = msb(json!([
        {"source":[0,1], "when":[0,8]},
        {"source":[8,1], "when":[8,8]}
    ]));
    // Both [0x80, 0] and [0, 0x80] would yield this payload.
    assert!(decode(&device, &[0x80]).unwrap_err().contains("ambiguous"));
    let valid = decode(&device, &[0x80, 0x01]).unwrap();
    assert_eq!(
        (valid.bit(0), valid.bit(15), valid.bit(16)),
        (Some(true), Some(true), None)
    );
    assert!(!valid.sent(16));

    // A partial match on the coordinate tag is not enough; the following
    // command within the same conditional group must also match.
    device.recipe = msb(json!([
        {"when":[0,8], "prefix":[10]},
        {"when":[0,8], "prefix":[1], "source":[0,1]},
        {"when":[8,8], "prefix":[10]},
        {"when":[8,8], "prefix":[2], "source":[8,1]}
    ]));
    let partial = decode(&device, &[10, 2, 128]).unwrap();
    assert_eq!((partial.packets, partial.skipped), (2, 2));
    assert!(!partial.sent(0) && partial.sent(8));
    assert_eq!(partial.bit(8), Some(true));
    assert!(decode(&device, &[10, 2, 0]).is_err());

    device.recipe = msb(json!([{"source":[0,2]}, {"source":[1,1]}]));
    assert!(decode(&device, &[0x80, 0x80, 0])
        .unwrap_err()
        .contains("bit 8"));
    assert_eq!(
        decode(&device, &[0x80, 0x80, 1]).unwrap().bit(8),
        Some(true)
    );
    device.recipe.frames[1].source = Some((usize::MAX, 1));
    assert!(decode(&device, &[0x80, 0x80, 1])
        .unwrap_err()
        .contains("range"));
}

#[test]
fn dense_distinct_conditionals_keep_a_unique_readback_within_budget() {
    use xumi::fabric::{
        description::compile,
        encode::{decode, Frame},
    };
    let mut device = compile(include_str!(
        "../experiments/stage184/description/device.toml"
    ))
    .unwrap()
    .device;
    device.bits = 4096 * 8;
    let mut image = Vec::new();
    device.recipe.frames = (0..4096u16)
        .map(|i| {
            let prefix = i.to_be_bytes();
            image.extend(prefix);
            image.push(0x80);
            let address = usize::from(i) * 8;
            Frame {
                prefix: prefix.to_vec(),
                source: Some((address, 1)),
                when: Some((address, 8)),
                ..Frame::default()
            }
        })
        .collect();

    let restored = decode(&device, &image).unwrap();
    assert_eq!((restored.packets, restored.skipped), (4096, 0));
    for address in 0..device.bits {
        assert!(restored.sent(address));
        assert_eq!(restored.bit(address), Some(address % 8 == 0));
    }
    image[12286] ^= 1;
    assert_eq!(
        decode(&device, &image).unwrap_err(),
        "invalid or truncated frame 4096 at byte 12285"
    );
    image[12286] ^= 1;
    assert_eq!(decode(&device, &image).unwrap().packets, 4096);
}

#[test]
fn a_coordinate_match_cannot_skip_another_valid_interpretation() {
    use xumi::fabric::{description::compile, encode::decode};
    let mut device = compile(include_str!(
        "../experiments/stage184/description/device.toml"
    ))
    .unwrap()
    .device;
    device.bits = 24;
    // In one interpretation 02 is a length, in the other it is fixed data.
    device.recipe = msb(json!([
        {"when":[0,8], "prefix":[65], "length":1, "data":[153], "source":[0,1]},
        {"when":[8,16], "prefix":[65], "data":[2], "source":[8,2]}
    ]));
    let error = decode(&device, &[65, 2, 153, 66]).unwrap_err();
    assert_eq!(error, "ambiguous conditional image");

    device.bits = 16;
    device.recipe = msb(json!([
        {"when":[0,8], "prefix":[1], "length":1, "data":[2,0], "trim":true},
        {"when":[0,8], "prefix":[3], "source":[0,1]},
        {"when":[8,8], "prefix":[1], "length":1, "data":[2], "trim":true},
        {"when":[8,8], "prefix":[3], "source":[8,1]}
    ]));
    let error = decode(&device, &[1, 1, 2, 3, 128]).unwrap_err();
    assert_eq!(error, "ambiguous conditional image");

    // A mandatory frame can consume the bytes of a seemingly valid tag.
    device.recipe = msb(json!([
        {"when":[0,8], "prefix":[16], "source":[0,1]},
        {"prefix":[16,128], "source":[8,1]}
    ]));
    let read = decode(&device, &[16, 128, 1]).unwrap();
    assert_eq!((read.packets, read.skipped), (1, 1));
    assert!(!read.sent(0) && read.sent(8));
}

#[test]
fn search_still_rejects_excessive_indistinguishable_trials() {
    use xumi::fabric::{description::compile, encode::decode};
    let mut device = compile(include_str!(
        "../experiments/stage184/description/device.toml"
    ))
    .unwrap()
    .device;
    // No tag can distinguish these 16 choices. Zero contradicts every
    // possible enabled group, so no early success or ambiguity can end it.
    device.bits = 128;
    device.recipe = msb(Value::Array(
        (0..16)
            .map(|i| json!({"source":[8*i,1],"when":[8*i,8]}))
            .collect(),
    ));
    assert_eq!(
        decode(&device, &[0; 8]).unwrap_err(),
        "conditional packet search budget exceeded"
    );
}
