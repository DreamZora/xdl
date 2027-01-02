//! Count-only package checking must match a full graph decode, including
//! unused records and the first rejected record in file order.
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use xumi::fabric::Device;

fn metadata(switches: &[u8]) -> Value {
    use std::fmt::Write;
    let mut identity = String::new();
    for byte in Sha256::digest(switches) {
        write!(identity, "{byte:02x}").unwrap();
    }
    json!({
        "schema":2,"part":"chip","package":"s","revision":"1",
        "switches_sha256":identity,
        "lut_inputs":2, "wires":4, "bits":8, "ones":[],
        "recipe":{"order":"msb","crc":"ccitt_false","frames":[{"source":[0,1]}]},
        "sites":[
            {"name":"a","kind":"lut","x":0,"y":0,"resources":[0],
             "pins":{"I0":0, "I1":2, "O":1},"params":[[0],[2],[4],[6]]},
            {"name":"b","kind":"lut","x":1,"y":0,"resources":[1],
             "pins":{"I0":2, "I1":0, "O":3},"params":[[8],[10],[12],[14]]}
        ]
    })
}

fn reject(device: Value, data: &[u8], error: &str) {
    let metadata = serde_json::to_vec(&device).unwrap();
    assert_eq!(
        Device::check_package(metadata.clone(), data).unwrap_err(),
        error
    );
    assert_eq!(
        Device::read_package(metadata.clone(), data).unwrap_err(),
        error
    );
    assert_eq!(Device::read(&metadata, data).unwrap_err(), error);
}

#[test]
fn count_only_and_materialized_decoding_agree_on_every_prefix() {
    let bytes: Vec<_> = [0u32, 1, 0, 0, 2, 3, 8, 2, 1, 15, 0, 1, 0x8000_0011, 1, 8]
        .into_iter()
        .flat_map(u32::to_le_bytes)
        .collect();
    for end in 0..=bytes.len() {
        let current = &bytes[..end];
        let count = match end {
            0 => 0,
            16 => 1,
            40 => 2,
            60 => 3,
            32..=39 | 56..=59 => {
                reject(
                    metadata(current),
                    current,
                    "switches.bin: truncated configuration",
                );
                continue;
            }
            _ => {
                reject(
                    metadata(current),
                    current,
                    "switches.bin: truncated switch header",
                );
                continue;
            }
        };
        let meta = serde_json::to_vec(&metadata(current)).unwrap();
        let (device, actual, id) = Device::check_package(meta.clone(), current).unwrap();
        let (loaded, graph, original) = Device::read_package(meta, current).unwrap();
        assert_eq!(actual, count);
        assert_eq!(actual, graph.edges.iter().map(Vec::len).sum::<usize>());
        assert_eq!(
            serde_json::to_value(device).unwrap(),
            serde_json::to_value(loaded).unwrap()
        );
        assert_eq!(original, id);
        if count == 3 {
            let last = graph.edges[0][1];
            assert_eq!(
                (last.to, last.delay_ps, last.invert, last.start),
                (1, 17, true, 2)
            );
            assert_eq!(graph.settings(last), [8]);
        }
    }
    let mut bad = bytes;
    bad[36] = 16;
    bad.push(0);
    reject(metadata(&bad), &bad, "switch 2 -> 3: bit 8 out of range");
    bad[16] = 4;
    reject(metadata(&bad), &bad, "switches.bin: invalid wire 4 -> 3");
    bad[16] = 2;
    bad[56] = 19;
    bad[36] = 15;
    reject(metadata(&bad), &bad, "switch 0 -> 1: bit 9 out of range");
}

#[test]
fn matching_shapes_cannot_hide_bad_pins_or_aliased_fields() {
    let mut data = metadata(&[]);
    let site = &mut data["sites"][1];
    site["pins"] = json!({"I0":0,"X":1,"O":3});
    reject(data.clone(), &[], "b: incompatible table pins for 4 rows");
    data["sites"][1]["pins"] = json!({"I0":0,"O":3});
    reject(data.clone(), &[], "b: incompatible table pins for 4 rows");
    data["sites"][1]["pins"] = json!({"I0":0,"I1":1,"O":4});
    reject(
        data.clone(),
        &[],
        "b: wire or configuration address out of range",
    );
    data["sites"][1]["pins"]["O"] = json!(3);
    data["sites"][1]["params"][3] = json!([13]);
    reject(data.clone(), &[], "b: aliased parameter bit 6");
    reject(
        data.clone(),
        &[0],
        "switches.bin: integrity mismatch with device.json",
    );
    data["sites"][1]["params"][3] = json!([]);
    reject(data.clone(), &[], "b: incomplete parameter mapping");
    data["sites"][1]["params"][3] = json!([14]);
    assert_eq!(
        Device::check_package(serde_json::to_vec(&data).unwrap(), &[])
            .unwrap()
            .1,
        0
    );
}

#[test]
fn compact_file_boundaries_preserve_order_offsets_and_error_priority() {
    use std::fs;
    let root = std::env::temp_dir().join(format!("xumi-compact-{}", std::process::id()));
    fs::create_dir(&root).unwrap();
    let path = root.join("switches.bin");
    for error in [
        Device::read_package_file(Vec::new(), &path).unwrap_err(),
        Device::check_package_file(Vec::new(), &path).unwrap_err(),
    ] {
        assert!(error.starts_with(&format!("{}: ", path.display())));
    }

    // The second header straddles 4 MiB. Its payload alone is larger than
    // a block and its last word differs from every preceding setting.
    const WORDS: u32 = 4 * 1024 * 1024 / 4;
    let mut bytes = Vec::new();
    for (from, to, flags, count, last) in [
        (0, 1, 3, WORDS - 5, 5),
        (2, 3, 7, WORDS + 1, 15),
        (0, 1, 0x8000_0011, 1, 8),
    ] {
        bytes.extend(
            [from, to, flags, count]
                .into_iter()
                .flat_map(u32::to_le_bytes),
        );
        bytes.resize(bytes.len() + 4 * (count as usize - 1), 0);
        bytes.extend(u32::to_le_bytes(last));
    }
    fs::write(&path, &bytes).unwrap();
    let meta = serde_json::to_vec(&metadata(&bytes)).unwrap();
    let (_, count, id) = Device::check_package_file(meta.clone(), &path).unwrap();
    let (_, graph, original) = Device::read_package_file(meta.clone(), &path).unwrap();
    let (_, borrowed, expected_id) = Device::read_package(meta, &bytes).unwrap();
    assert_eq!(count, 3);
    assert_eq!(original, expected_id);
    assert_eq!(id, original);
    assert_eq!(graph.writes, borrowed.writes);
    assert_eq!(
        serde_json::to_value(&graph.edges).unwrap(),
        serde_json::to_value(borrowed.edges).unwrap()
    );
    assert_eq!(graph.settings(graph.edges[2][0]).last(), Some(&15));
    let last = graph.edges[0][1];
    assert_eq!((last.start, last.invert), (2 * WORDS - 4, true));
    assert_eq!(graph.settings(last), [8]);

    let fail = |data: Value, input: &[u8], error: &str| {
        fs::write(&path, input).unwrap();
        let meta = serde_json::to_vec(&data).unwrap();
        assert_eq!(
            Device::read_package_file(meta.clone(), &path).unwrap_err(),
            error
        );
        assert_eq!(Device::check_package_file(meta, &path).unwrap_err(), error);
    };
    let end = bytes.len();
    bytes[end - 4] = 18;
    fail(
        metadata(&bytes),
        &bytes,
        "switch 0 -> 1: bit 9 out of range",
    );
    bytes[16] = 16;
    bytes.push(0);
    fail(
        metadata(&bytes),
        &bytes,
        "switch 0 -> 1: bit 8 out of range",
    );
    bytes.truncate(16);
    bytes[12..].copy_from_slice(&u32::MAX.to_le_bytes());
    fail(
        metadata(&bytes),
        &bytes,
        "switches.bin: truncated configuration",
    );
    let mut invalid = metadata(&[]);
    invalid["sites"][1]["params"][3] = json!([]);
    fail(
        invalid,
        &bytes,
        "switches.bin: integrity mismatch with device.json",
    );
    fs::remove_file(path).unwrap();
    fs::remove_dir(root).unwrap();
}
