//! Compare independent port intent, not a golden dump of the whole design.
use serde_json::{json, Value};
use std::fs;
use std::path::PathBuf;
use std::process::Command;

struct Project(PathBuf);

impl Project {
    fn new(label: &str, source: &str) -> Self {
        let path = std::env::temp_dir().join(format!("xumi memory {label} {}", std::process::id()));
        fs::create_dir(&path).unwrap();
        fs::write(path.join("circuit.xum"), source).unwrap();
        Self(path)
    }

    fn check(&self, spec: &str, code: i32, args: &[&str]) -> Value {
        fs::write(self.0.join("port contract.json"), spec).unwrap();
        let out = Command::new(env!("CARGO_BIN_EXE_xumi"))
            .env_clear()
            .current_dir(&self.0)
            .args(["memory", "circuit.xum", "--check", "port contract.json"])
            .args(args)
            .output()
            .unwrap();
        assert_eq!(out.status.code(), Some(code), "{out:?}");
        if code == 1 {
            assert!(out.stdout.is_empty());
            assert!(String::from_utf8(out.stderr)
                .unwrap()
                .contains("E_MEMORY_CONTRACT"));
            return Value::Null;
        }
        assert!(out.stderr.is_empty(), "{out:?}");
        let result: Value = serde_json::from_slice(&out.stdout).unwrap();
        assert_eq!(result["format"], "xumi-memory-check-v1");
        result
    }
}

impl Drop for Project {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

#[test]
fn combinational_rom_contracts_are_matched_by_path_not_by_count_or_position() {
    let p = Project::new(
        "rom",
        "module catalog(in clk:clock, in rst:bit, out a:uint[8],out b:uint[8]){
        sync rising(clk) reset high(rst) {
            rom first:uint[8] depth 2 init A
            rom second:uint[8] depth 2 init A
            port x=read_now(first,0)
            port y=read_now(second,1)
            drive a=x drive b=y
        }
    }",
    );
    fs::write(p.0.join("contents.hex"), "01\n02\n").unwrap();
    let args = ["--image", "A=contents.hex"];
    let bank = |name: &str| {
        json!({"path": format!("catalog.{name}"),"width":8,"depth":2,
        "word":{"type":"uint[8]"},"read":{"mode":"read_now","control":null,"latency":0},"write":null})
    };
    let contract = |paths: &[&str]| {
        json!({"format":"xumi-memory-contract-v1","top":"catalog",
        "banks": paths.iter().map(|name| bank(name)).collect::<Vec<_>>()})
        .to_string()
    };
    let valid = contract(&["second", "first"]);
    let result = p.check(&valid, 0, &args);
    assert_eq!(result["checked"], 2);
    assert_eq!(result["status"], "matched");
    let uncovered = p.check(&contract(&["second"]), 3, &args);
    assert_eq!(uncovered["status"], "incomplete");
    assert_eq!(uncovered["uncovered"], json!(["catalog.first"]));
    let missing = p.check(&contract(&["renamed", "first"]), 2, &args);
    assert_eq!(missing["checked"], 1);
    assert_eq!(missing["missing"], json!(["catalog.renamed"]));
    assert_eq!(missing["uncovered"], json!(["catalog.second"]));
    p.check(&contract(&["first", "first"]), 1, &args);
    p.check(
        &valid.replacen("\"depth\":2", "\"depth\":7,\"depth\":2", 1),
        1,
        &args,
    );
    p.check(
        &valid.replace("\"write\":null", "\"unexpected\":null"),
        1,
        &args,
    );
    assert_eq!(p.check(&valid, 0, &args), result);
}

#[test]
#[cfg(feature = "named-data")]
fn same_width_and_same_pins_do_not_hide_word_order_or_domain_edits() {
    let source = include_str!("../experiments/stage132/coefficients.xum");
    let intent = include_str!("../experiments/stage132/contract/coefficients.json");
    let p = Project::new("dual", source);
    let ok = p.check(intent, 0, &[]);
    assert_eq!(ok["checked"], 1);
    for (old, new, field, line) in [
        (
            "odd: sint[5], even: sint[5]",
            "even: sint[5], odd: sint[5]",
            "word",
            18,
        ),
        ("Pair", "RenamedPair", "word", 18),
        ("falling(clk)", "rising(clk)", "read", 13),
        ("low(clear)", "high(clear)", "read", 13),
        ("rising(cfg_clk)", "falling(cfg_clk)", "write", 19),
        ("update, mask)", "update)", "write", 19),
    ] {
        fs::write(p.0.join("circuit.xum"), source.replace(old, new)).unwrap();
        let result = p.check(intent, 2, &[]);
        assert_eq!(result["status"], "mismatch");
        assert_eq!(result["differences"].as_array().unwrap().len(), 1);
        let item = &result["differences"][0];
        assert_eq!(item["field"], field);
        assert_eq!(item["line"], line);
        assert_eq!(item["source"], "circuit.xum");
        assert_ne!(item["expected"], item["actual"]);
    }
    fs::write(
        p.0.join("circuit.xum"),
        format!("// comments move declarations\n{source}"),
    )
    .unwrap();
    assert_eq!(p.check(intent, 0, &[]), ok);
}
