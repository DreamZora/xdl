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
