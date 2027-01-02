use serde_json::json;
use xumi::fabric::{
    description::compile,
    encode::{encode, Recipe},
};

const DEVICE: &str = include_str!("../experiments/stage191/device.toml");
const LEGACY: &str = include_str!("../experiments/stage184/description/device.toml");

#[test]
fn checked_ranges_preserve_unaligned_order_and_first_error() {
    let mut bits = [0; 19];
    for at in [0, 3, 10, 17, 18] {
        bits[at] = 1;
    }
    let mut recipe: Recipe = serde_json::from_value(json!({
        "order":"lsb", "crc":"x25", "frames":[
            {"source":[0,1]},
            {"source":[3,2], "when":[4,7]},
            {"prefix":[255], "when":[4,6]},
        ]
    }))
    .unwrap();
    // The window 3..19 contains data in both partial bytes. Bit 10 is
    // inside the first predicate and exactly one past the second.
    assert_eq!(encode(&bits, &recipe).unwrap(), [9, 129, 192]);
    recipe.frames[1].when = Some((4, 6));
    assert_eq!(
        encode(&bits, &recipe).unwrap_err(),
        "omitted nonzero source bit at 10"
    );
    recipe.frames[1].source = Some((8, 1));
    assert_eq!(
        encode(&bits, &recipe).unwrap_err(),
        "omitted nonzero source bit at 10"
    );
    bits[18] = 2;
    assert_eq!(
        encode(&bits, &recipe).unwrap_err(),
        "non-binary configuration bit at 18"
    );
}

#[test]
fn derived_bits_never_displace_data_on_either_side_of_the_gap() {
    let target = compile(DEVICE).unwrap().device;
    let mut bits = vec![0; target.bits as usize];
    let first = 3219;
    // Last bit before ECC, first after ECC, and the top bit of the frame.
    for at in [1599, 1600, 3218] {
        bits[first + at] = 1;
    }
    let image = encode(&bits, &target.recipe).unwrap();
    let mut words = [0u32; 101];
    words[49] = 1 << 31;
    // Labels in order: 0x99f, 0x9ad, 0xfff. Their xor is 0xfcd (9 ones).
    words[50] = (1 << 13) | 0xfcd;
    words[100] = 1 << 31;
    let expected: Vec<_> = words.into_iter().flat_map(u32::to_be_bytes).collect();
    assert_eq!(&image[7..411], expected);
    assert_eq!(&image[411..416], &[0, 0x35, 0x12, 0, 101]);
    assert!(image[416..820].iter().all(|&b| b == 0));
}

#[test]
fn a_second_geometry_reorders_words_and_fields_without_ecc() {
    let recipe = serde_json::from_value(json!({
        "order":"msb","crc":"ccitt_false","frames":[{"bank":{
            "frame_bytes":6, "word_bytes":3, "endian":"little", "padding":1,
            "fields":[{"field":"length","bytes":2,"endian":"little"},
                      {"field":"words","bytes":1,"endian":"big"}],
            "records":[{"region":4,"address":0,"source":0}]
        }}]
    }))
    .unwrap();
    let mut bits = [0; 48];
    for at in [0, 15, 17, 31, 38, 45] {
        bits[at] = 1;
    }
    assert_eq!(
        encode(&bits, &recipe).unwrap(),
        [6, 0, 2, 128, 1, 64, 1, 2, 4, 0, 0, 0, 0, 0, 0]
    );
}

#[test]
fn reject_bad_group_members_unreachable_fields_and_oversized_banks() {
    for (from, to, error) in [
        ("site=\"idle_A\"", "site=\"not_bonded\"", "unknown member"),
        (
            "triggers = [\"first\"]",
            "triggers = [\"alternate\"]",
            "not a member",
        ),
        ("bit=7,", "bit=8,", "duplicate"),
        (
            "address=0x1235",
            "address=0x1234",
            "duplicate frame address",
        ),
        ("address=0x1235", "address=0x11235", "does not fit"),
        ("bits=2016", "bits=2015", "ECC covers"),
        ("column=0x420", "column=0x400", "reserved"),
        ("at = 1600", "at = 3220", "outside frame"),
        ("source=6438", "source=6439", "invalid configuration range"),
        (
            "source=6438",
            "source=6437",
            "unreferenced configuration bit at 9656",
        ),
        ("padding = 2", "padding = 99999999", "budget"),
        ("word_bytes = 4", "word_bytes = 3", "whole words"),
    ] {
        let reason = compile(&DEVICE.replace(from, to)).unwrap_err();
        assert!(reason.contains(error), "{from}: {reason}");
    }
    let conflict = format!(
        r#"{DEVICE}
[[groups]]
name = "inhibit"
triggers = ["first"]
members = [{{site="first",bit=8,value=false}}]
"#
    );
    let reason = compile(&conflict).unwrap_err();
    for part in ["bit 8", "\"A\"", "inhibit", "first"] {
        assert!(reason.contains(part), "{reason}");
    }
    let device = compile(DEVICE).unwrap().device;
    assert_eq!(device.sites[0].writes, [6439, 14, 17]);
    assert!(device.sites[1].writes.is_empty());
}

#[test]
fn passive_resource_bits_do_not_add_sites_or_trigger_groups_by_name() {
    let part = DEVICE
        .replace(
            r#""idle_a", "idle_b""#,
            r#""idle_a", "idle_b", "row", "first""#,
        )
        .replace("site=\"idle_A\"", "resource=\"row\"")
        .replace("site=\"idle_B\"", "resource=\"idle_b\"");
    let original = compile(DEVICE).unwrap();
    let data = compile(&part).unwrap();
    assert_eq!(data.device.sites.len(), original.device.sites.len());
    assert_eq!(data.device.sites[0].writes, [6439, 14, 17]);
    assert_eq!(
        data.device.sites[0].resources,
        original.device.sites[0].resources
    );
    let group = &data.bindings["groups"][0]["members"];
    assert_eq!(group[0], json!({"site":"first","bit":3219,"value":true}));
    assert_eq!(group[1], json!({"resource":"row","bit":7,"value":false}));
    for (from, to, error) in [
        (
            "resource=\"row\"",
            "resource=\"absent\"",
            "unknown member resource",
        ),
        (
            "resource=\"row\"",
            "resource=\"row\",site=\"idle_A\"",
            "exactly one",
        ),
        ("resource=\"row\",", "", "exactly one"),
        ("site=\"first\"", "resource=\"first\"", "not a member"),
        ("bit=7,", "bit=8,", "duplicate"),
    ] {
        let reason = compile(&part.replace(from, to)).unwrap_err();
        assert!(reason.contains(error), "{reason}");
    }
}

#[test]
fn restarting_the_crc_is_not_a_hardware_reset_guarantee() {
    for field in ["trim = true", "when = [0, 8]"] {
        let text = LEGACY.replace(
            "source = [0, 1]",
            &format!("source = [0, 1], reset = true, {field}"),
        );
        assert!(compile(&text).unwrap_err().contains("zero_reset"));
        let declared = format!("zero_reset = \"fixture: bank clear before load\"\n{text}");
        assert!(compile(&declared).is_ok());
    }
}
