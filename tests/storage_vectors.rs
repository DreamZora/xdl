//! Replay the independently exported 8b expectations through standalone RAM ports.
//! This does not lower Xumi. Only the test implements the FIFO's pointer logic.
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::{collections::BTreeSet, env, fs, path::PathBuf};
use xumi::sim::memory::{Bits, Memory, Read, Write};

#[derive(Clone, Copy)]
struct Case {
    mode: &'static str,
    width: usize,
    depth: usize,
    samples: usize,
}

fn inventory() -> Vec<Case> {
    let mut cases = Vec::new();
    for width in [1, 8, 17] {
        for (depth, samples) in [(1, 110), (3, 114), (5, 120), (8, 123), (9, 132)] {
            for mode in ["read_old", "read_new", "read_now"] {
                cases.push(Case {
                    mode,
                    width,
                    depth,
                    samples,
                });
            }
        }
        for depth in [1, 2, 3, 5, 8, 9, 16] {
            cases.push(Case {
                mode: "fifo",
                width,
                depth,
                samples: 294 + 8 * depth,
            });
        }
    }
    cases
}

fn bits(n: usize) -> u32 {
    (usize::BITS - n.leading_zeros()).max(1)
}

fn word(b: Bits<u64>) -> Value {
    json!({"value": b.value, "known": b.known})
}

fn known(value: u64, width: usize) -> Value {
    json!({"value": value, "known": (1u64 << width) - 1})
}

impl Case {
    fn name(&self) -> String {
        format!("{}_W{}_D{}", self.mode, self.width, self.depth)
    }

    fn metadata(self) -> Value {
        let w = self.width;
        let a = bits(self.depth - 1);
        let (top, inputs, outputs) = if self.mode == "fifo" {
            (
                "Fifo",
                json!({"rst":1,"valid_in":1,"data_in":w,"ready_out":1}),
                json!({"ready_in":1,"valid_out":1,"data_out":w,"used":bits(self.depth)}),
            )
        } else {
            (
                "Ram",
                json!({"rst":1,"re":1,"raddr":a,"we":1,"waddr":a,"wdata":w,"mask":w}),
                json!({"q":w}),
            )
        };
        json!({"top":top,"params":{"W":w,"D":self.depth},"inputs":inputs,"outputs":outputs,
               "clock":"clk","edge":"rising","samples":self.samples})
    }

    fn memory(self) -> Memory<u64> {
        let read = match self.mode {
            "read_old" => Read::Old,
            "read_new" => Read::New,
            "read_now" | "fifo" => Read::Now,
            _ => unreachable!(),
        };
        Memory::ram(self.width, self.depth, read, None).unwrap()
    }

    fn replay(self, inputs: &str, oracle: &str) -> Result<Vec<Value>, String> {
        let mut mem = self.memory();
        let mut fifo = Fifo::default();
        let meta = self.metadata();
        let ports = meta["inputs"].as_object().unwrap();
        let mut rows = Vec::new();
        let mut stimuli = inputs.lines();
        let mut expected = oracle.lines();
        for sample in 1..=self.samples {
            let parse = |line: Option<&str>, file: &str| -> Result<Value, String> {
                let s = line.ok_or_else(|| format!("sample {sample}: missing {file}"))?;
                serde_json::from_str(s).map_err(|e| format!("sample {sample}: {file}: {e}"))
            };
            let row = parse(stimuli.next(), "inputs")?;
            let trace = parse(expected.next(), "oracle")?;
            let pins = &row["inputs"];
            if row.as_object().map(|m| m.len()) != Some(1)
                || pins.as_object().map(|m| m.len()) != Some(ports.len())
            {
                return Err(format!("sample {sample}: invalid inputs {row}"));
            }
            for (pin, width) in ports {
                if pins[pin]
                    .as_u64()
                    .is_none_or(|n| n >= (1u64 << width.as_u64().unwrap()))
                {
                    return Err(format!("sample {sample}: invalid {pin} in {pins}"));
                }
            }
            let pin = |key: &str| pins[key].as_u64().unwrap();
            let reset = pin("rst") == 1;
            if sample == 1 && !reset {
                return Err("sample 1: expected reset".into());
            }
            let (mut before, after) = if self.mode == "fifo" {
                fifo.step(
                    self,
                    &mut mem,
                    reset,
                    pin("valid_in") == 1,
                    pin("data_in"),
                    pin("ready_out") == 1,
                )
                .map_err(|e| format!("sample {sample}: {e}"))?
            } else {
                let addr = pin("raddr") as usize;
                let before = json!({"q":word(mem.output(addr))});
                let write = (pin("we") == 1).then(|| Write {
                    address: pin("waddr") as usize,
                    data: pin("wdata"),
                    mask: pin("mask"),
                });
                mem.edge(
                    reset,
                    addr,
                    self.mode == "read_now" || pin("re") == 1,
                    write,
                )
                .map_err(|e| format!("sample {sample}: {e:?}"))?;
                (before, json!({"q":word(mem.output(addr))}))
            };
            if sample == 1 && self.mode != "read_now" {
                before = Value::Null;
            }
            check_trace(sample, &trace, &before, &after)?;
            rows.push(json!({"inputs":pins,"before":before,"after":after}));
        }
        if stimuli.next().is_some() || expected.next().is_some() {
            return Err(format!("extra row after sample {}", self.samples));
        }
        Ok(rows)
    }
}

fn check_trace(sample: usize, trace: &Value, before: &Value, after: &Value) -> Result<(), String> {
    if trace["sample"] != sample || trace.as_object().map(|row| row.len()) != Some(3) {
        return Err(format!("sample {sample}: invalid oracle row {trace}"));
    }
    for (phase, actual) in [("before", before), ("after", after)] {
        if trace.get(phase) == Some(actual) {
            continue;
        }
        let want = &trace[phase];
        if let Some(ports) = actual.as_object() {
            for (port, got) in ports {
                if want.get(port) != Some(got) {
                    return Err(format!(
                        "sample {sample} {phase}.{port}: expected {}, got {got}",
                        want[port]
                    ));
                }
            }
        }
        return Err(format!(
            "sample {sample} {phase}: expected {want}, got {actual}"
        ));
    }
    Ok(())
}

#[derive(Default)]
struct Fifo {
    head: usize,
    tail: usize,
    used: usize,
    blocked: Option<u64>,
}

impl Fifo {
    fn observe(&self, c: Case, mem: &Memory<u64>, ready: bool) -> Value {
        let data = if self.used == 0 {
            known(0, c.width)
        } else {
            word(mem.output(self.head))
        };
        json!({
            "ready_in":known((self.used < c.depth || ready) as u64, 1),
            "valid_out":known((self.used != 0) as u64, 1),
            "data_out":data,
            "used":known(self.used as u64, bits(c.depth) as usize),
        })
    }

    fn step(
        &mut self,
        c: Case,
        mem: &mut Memory<u64>,
        reset: bool,
        valid: bool,
        data: u64,
        ready: bool,
    ) -> Result<(Value, Value), String> {
        let before = self.observe(c, mem, ready);
        if !reset && self.blocked.is_some_and(|v| !valid || v != data) {
            return Err("producer changed a blocked offer".into());
        }
        let pop = self.used != 0 && ready;
        let push = valid && (self.used < c.depth || ready);
        let write = push.then_some(Write {
            address: self.tail,
            data,
            mask: (1u64 << c.width) - 1,
        });
        mem.edge(reset, self.head, true, write)
            .map_err(|e| format!("{e:?}"))?;
        if reset {
            *self = Self::default();
        } else {
            self.blocked = (valid && !push).then_some(data);
            if pop {
                self.head = (self.head + 1) % c.depth;
                self.used -= 1;
            }
            if push {
                self.tail = (self.tail + 1) % c.depth;
                self.used += 1;
            }
        }
        Ok((before, self.observe(c, mem, ready)))
    }
}

#[test]
#[ignore = "export with python3 -m experiments.stage8b.storage --export $XUMI_STORAGE_DIR"]
fn exported_storage_vectors() {
    let root = PathBuf::from(env::var_os("XUMI_STORAGE_DIR").expect("set XUMI_STORAGE_DIR"));
    let cases = inventory();
    let names: BTreeSet<_> = fs::read_dir(&root)
        .unwrap()
        .map(|e| e.unwrap().file_name().into_string().unwrap())
        .collect();
    assert_eq!(names, cases.iter().map(Case::name).collect());
    let mut digest = Sha256::new();
    let mut totals = [(0, 0); 2];
    let mut before = 0;
    for c in cases {
        let name = c.name();
        let read = |file: &str| {
            let path = root.join(&name).join(file);
            fs::read_to_string(&path).unwrap_or_else(|e| panic!("{}: {e}", path.display()))
        };
        let meta: Value = serde_json::from_str(&read("case.json")).unwrap();
        assert_eq!(meta, c.metadata(), "{name}");
        let rows = c
            .replay(&read("inputs.jsonl"), &read("oracle.jsonl"))
            .unwrap_or_else(|e| panic!("{name}: {e}"));
        before += rows.iter().filter(|row| !row["before"].is_null()).count();
        let total = &mut totals[usize::from(c.mode == "fifo")];
        total.0 += 1;
        total.1 += rows.len();
        // Same canonical serialization as experiments/stage8b/storage/test_oracle.py.
        digest.update(serde_json::to_vec(&(name, rows)).unwrap());
    }
    assert_eq!(totals, [(45, 5391), (21, 7230)]);
    assert_eq!(before, 12570);
    let hash: String = digest
        .finalize()
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect();
    assert_eq!(
        hash,
        "a9ad44d293aa1565d42365d06c21b33f7d8be4d33a9f8cdb2d581bb2cce10d09"
    );
    eprintln!("RAM and FIFO (cases, samples): {totals:?}, before: {before}");
}

#[test]
fn masked_collision_rejects_wrong_policy_masks_and_incomplete_traces() {
    let case = Case {
        mode: "read_new",
        width: 8,
        depth: 3,
        samples: 2,
    };
    let inputs = r#"{"inputs":{"rst":1,"re":1,"we":1,"mask":255,"wdata":255,"waddr":0,"raddr":0}}
{"inputs":{"rst":0,"re":1,"we":1,"mask":85,"wdata":255,"waddr":0,"raddr":0}}"#;
    let oracle = r#"{"sample":1,"before":null,"after":{"q":{"value":0,"known":255}}}
{"sample":2,"before":{"q":{"value":0,"known":255}},"after":{"q":{"value":85,"known":85}}}"#;
    case.replay(inputs, oracle).unwrap();
    let old = Case {
        mode: "read_old",
        ..case
    };
    assert!(old
        .replay(inputs, oracle)
        .unwrap_err()
        .contains("sample 2 after.q"));
    let wrong = oracle.replace(r#""known":85"#, r#""known":255"#);
    assert!(case
        .replay(inputs, &wrong)
        .unwrap_err()
        .contains("sample 2 after.q"));
    let wrong = oracle.replace(r#""before":{"q":{"value":0"#, r#""before":{"q":{"value":1"#);
    assert!(case
        .replay(inputs, &wrong)
        .unwrap_err()
        .contains("sample 2 before.q"));
    assert!(case.replay(&inputs.replace("255", "256"), oracle).is_err());
    assert!(case.replay(inputs.lines().next().unwrap(), oracle).is_err());
    assert!(case.replay(inputs, oracle.lines().next().unwrap()).is_err());
    assert!(case.replay(inputs, &format!("{oracle}\n{oracle}")).is_err());
    assert!(case
        .replay(inputs, &oracle.replace("\"sample\":2", "\"sample\":3"))
        .is_err());
}

#[test]
fn full_depth_one_fifo_delivers_old_head_before_replacement() {
    let case = Case {
        mode: "fifo",
        width: 8,
        depth: 1,
        samples: 4,
    };
    let mut mem = case.memory();
    let mut fifo = Fifo::default();
    let mut step = |reset, data, ready| fifo.step(case, &mut mem, reset, true, data, ready);
    step(true, 1, true).unwrap();
    step(false, 3, true).unwrap();
    let (_, held) = step(false, 4, false).unwrap();
    assert_eq!(held["ready_in"], known(0, 1));
    assert!(step(false, 5, true).unwrap_err().contains("blocked offer"));
    let (before, after) = step(false, 4, true).unwrap();
    assert_eq!(before["ready_in"], known(1, 1));
    assert_eq!(before["data_out"], known(3, 8));
    assert_eq!(after["data_out"], known(4, 8));
    assert_eq!(after["used"], known(1, 1));
}
