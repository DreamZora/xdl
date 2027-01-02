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
