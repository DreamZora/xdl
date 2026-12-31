//! Replay accepted memory transactions, without running a CPU or an AXI adapter.
use serde::Deserialize;
use sha2::{Digest, Sha256};
use xumi::sim::memory::{Bits, Memory, Read, Write};

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Case {
    stage: String,
    profile: String,
    rom: String,
    ram: String,
    #[serde(rename = "final")]
    expected: String,
    resets: Vec<usize>,
    events: Vec<Event>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Event {
    sample: usize,
    memory: String,
    offset: usize,
    write: bool,
    mask: u8,
    data: u32,
}

fn image(hex: &str, depth: usize) -> Vec<u64> {
    assert_eq!(hex.len(), 8 * depth);
    hex.as_bytes()
        .as_chunks::<8>()
        .0
        .iter()
        .map(|word| {
            let word = u32::from_str_radix(std::str::from_utf8(word).unwrap(), 16).unwrap();
            u64::from(word.swap_bytes())
        })
        .collect()
}

fn check(mem: &Memory<u64>, address: usize, expected: u64, label: &str) {
    let Bits { value, known } = mem.output(address);
    assert_eq!(
        known,
        u64::from(u32::MAX),
        "{label} word {address} known bits"
    );
    assert_eq!(value, expected, "{label} word {address}");
}

fn check_all(mem: &Memory<u64>, words: &[u64], label: &str) {
    for (address, &expected) in words.iter().enumerate() {
        check(mem, address, expected, label);
    }
}

fn replay(case: &Case, depth: usize) {
    let name = format!("{}/{}", case.stage, case.profile);
    let code = image(&case.rom, depth);
    let mut data = image(&case.ram, depth);
    let mut rom = Memory::rom(32, depth, Read::Now, &code).unwrap();
    let mut ram = Memory::ram(32, depth, Read::Now, Some(&data)).unwrap();
    check_all(&rom, &code, &format!("{name} initial ROM"));
    check_all(&ram, &data, &format!("{name} initial RAM"));

    let mut resets = case.resets.iter().copied().peekable();
    let mut previous = 0;
    for e in &case.events {
        while let Some(n) = resets.next_if(|&n| n < e.sample) {
            assert!(n > previous, "{name} unexpected reset at {n}");
            previous = n;
            rom.edge(true, 0, true, None).unwrap();
            ram.edge(true, 0, true, None).unwrap();
            check_all(&rom, &code, &format!("{name} ROM reset {n}"));
            check_all(&ram, &data, &format!("{name} RAM reset {n}"));
        }
        let label = format!("{name} sample {} {} +{:#x}", e.sample, e.memory, e.offset);
        assert!(
            e.sample > previous && resets.peek() != Some(&e.sample),
            "{label}"
        );
        previous = e.sample;
        let address = e.offset / 4;
        assert!(e.offset % 4 == 0 && address < depth, "{label}");
        let (mem, old) = match e.memory.as_str() {
            "rom" if !e.write => (&mut rom, code[address]),
            "ram" => (&mut ram, data[address]),
            _ => panic!("invalid memory access at {label}"),
        };
        check(mem, address, old, &format!("{label} before"));
        let write = if e.write {
            assert!(e.mask <= 15, "{label}");
            // Update the reference one byte at a time. The port uses a bit mask.
            let mut bytes = (old as u32).to_le_bytes();
            let mut mask = 0;
            for (lane, byte) in e.data.to_le_bytes().into_iter().enumerate() {
                if e.mask & (1 << lane) != 0 {
                    bytes[lane] = byte;
                    mask |= 0xff << (8 * lane);
                }
            }
            data[address] = u64::from(u32::from_le_bytes(bytes));
            Some(Write {
                address,
                data: u64::from(e.data),
                mask,
            })
        } else {
            assert_eq!(e.mask, 0, "{label}");
            assert_eq!(old, u64::from(e.data), "{label} read data");
            None
        };
        mem.edge(false, address, true, write).unwrap();
        check(
            mem,
            address,
            if e.write { data[address] } else { old },
            &format!("{label} after"),
        );
    }
    assert_eq!(resets.next(), None, "{name} unconsumed reset");
    check_all(&rom, &code, &format!("{name} final ROM"));
    check_all(
        &ram,
        &image(&case.expected, depth),
        &format!("{name} final RAM"),
    );
}

#[test]
fn little_endian_lanes_survive_reset() {
    // The archived firmware only issues full-word stores.
    let case = serde_json::json!({
        "stage": "unit", "profile": "lanes", "resets": [1, 5],
        "rom": "7856341201020304", "ram": "efbeadde44332211", "final": "ef45ad01dd33bb11",
        "events": [
            {"sample":2, "memory":"rom", "offset":0, "write":false, "mask":0, "data":0x12345678},
            {"sample":3, "memory":"ram", "offset":4, "write":true, "mask":5, "data":0xaabbccddu32},
            {"sample":4, "memory":"ram", "offset":0, "write":true, "mask":10, "data":0x01234567},
            {"sample":6, "memory":"ram", "offset":4, "write":false, "mask":0, "data":0x11bb33dd},
            {"sample":7, "memory":"rom", "offset":4, "write":false, "mask":0, "data":0x04030201}
        ]
    });
    replay(&serde_json::from_value(case).unwrap(), 2);
}

#[test]
#[ignore = "set XUMI_STORAGE_MCU to the JSON exported by python3 -m experiments.stage8b.mcu --export"]
fn archived_mcu_ports() {
    let path = std::env::var_os("XUMI_STORAGE_MCU").expect("missing XUMI_STORAGE_MCU");
    let bytes = std::fs::read(path).unwrap();
    let cases: Vec<Case> = serde_json::from_slice(&bytes).unwrap();
    let expected = [
        ("r4c", "basic", 65),
        ("r4c", "full", 99),
        ("r4c", "moved", 99),
        ("r4c", "reboot", 141),
        ("r4c", "scale", 128),
        ("r4c", "scale_plus", 130),
        ("r6a2", "irq", 178),
        ("r6a2", "moved", 178),
        ("r6a2", "poll", 172),
        ("r6a2", "poll_moved", 172),
    ];
    assert_eq!(cases.len(), expected.len());
    for (case, (stage, profile, count)) in cases.iter().zip(expected) {
        assert_eq!(
            (case.stage.as_str(), case.profile.as_str()),
            (stage, profile)
        );
        assert_eq!(case.events.len(), count, "{stage}/{profile}");
        let resets: &[usize] = if profile == "reboot" { &[1, 476] } else { &[1] };
        assert_eq!(case.resets, resets, "{stage}/{profile}");
        replay(case, 256);
    }
    // Pin all 1,362 events and images, including stores of zero and unfetched
    // bytes. Sorting object keys keeps this independent of JSON formatting.
    let json: serde_json::Value = serde_json::from_slice(&bytes).unwrap();
    let digest: String = Sha256::digest(serde_json::to_vec(&json).unwrap())
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect();
    assert_eq!(
        digest,
        "5b7a4aca97cab4b4ed1fd1ea49f092e14e202daba5a192be24c0f2643fc30349"
    );
}
