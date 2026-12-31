//! Exercise the public CLI, both persistent sessions, and offline replay.
use serde_json::{json, Value};
use std::fs;
use std::io::{BufRead, BufReader, Write};
use std::path::PathBuf;
use std::process::{Command, Stdio};
use std::sync::mpsc;
use std::thread;
use std::time::Duration;

const TOP: &str = "module Lookup(in clk: clock, in rst: bit, in addr: uint[1], out q: uint[8]) {
    sync rising(clk) reset high(rst) {
        rom words: uint[8] depth 2 init CODE
        port data = read_now(words, addr)
        drive q = data
    }
}";
const A: &str = "12\n34\n";
const B: &str = "ab\ncd\n";
const BAD: &str = "12\n100\n";
const LOAD: &[&str] = &["lookup.xum", "--image", "CODE=code.hex"];
const V1: &str = r#"{"version":1,"top":"lookup.xum","images":{"CODE":"code.hex"},"emit":["ir"],"events":"events","capture":true}"#;

struct Project(PathBuf);

impl Project {
    fn new(name: &str) -> Self {
        let path = std::env::temp_dir().join(format!("xumi-images-{}-{name}", std::process::id()));
        fs::create_dir(&path).unwrap();
        let p = Self(path);
        p.write("lookup.xum", TOP);
        p.write("code.hex", A);
        p.write("events", r#"{"inputs":{"clk":0,"rst":0,"addr":1}}"#);
        p
    }

    fn write(&self, path: &str, text: &str) {
        fs::write(self.0.join(path), text).unwrap();
    }

    fn xumi(&self) -> Command {
        let mut cmd = Command::new(env!("CARGO_BIN_EXE_xumi"));
        cmd.env_clear().current_dir(&self.0);
        cmd
    }

    fn cold(&self) -> Value {
        let out = self
            .xumi()
            .args(LOAD)
            .args(["--emit", "ir"])
            .output()
            .unwrap();
        assert!(out.status.success(), "{out:?}");
        serde_json::from_slice(&out.stdout).unwrap()
    }

    fn rejects(&self, args: &[&str], message: &str) {
        let out = self.xumi().args(args).output().unwrap();
        assert!(
            !out.status.success() && out.stdout.is_empty(),
            "{args:?} {out:?}"
        );
        assert!(
            String::from_utf8_lossy(&out.stderr).contains(message),
            "{args:?} {out:?}"
        );
    }

    // Requests run with stdin open so tests can change a file between replies.
    fn session(&self, args: &[&str], test: impl FnOnce(&mut dyn FnMut(&str) -> Value)) {
        let mut child = self
            .xumi()
            .args(args)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .spawn()
            .unwrap();
        let out = BufReader::new(child.stdout.take().unwrap());
        let (tx, rx) = mpsc::channel();
        let reader = thread::spawn(move || {
            for line in out.lines() {
                tx.send(line.unwrap()).unwrap();
            }
        });
        let mut ok = true;
        test(&mut |request| {
            writeln!(child.stdin.as_mut().unwrap(), "{request}").unwrap();
            let Ok(line) = rx.recv_timeout(Duration::from_secs(5)) else {
                let _ = child.kill();
                panic!("no response to {request}: {:?}", child.wait());
            };
            let reply: Value = serde_json::from_str(&line).unwrap();
            ok &= reply["ok"] == true;
            reply
        });
        assert_eq!(child.wait().unwrap().code(), Some(i32::from(!ok)));
        reader.join().unwrap();
        assert!(rx.try_recv().is_err());
    }

    fn replay(&self, bundle: &Value, verify: bool, success: bool) -> Value {
        self.write("bundle.json", &bundle.to_string());
        let mut cmd = self.xumi();
        cmd.args(["--replay-bundle", "bundle.json"]);
        if verify {
            cmd.arg("--verify-files");
        }
        let out = cmd.output().unwrap();
        assert_eq!(out.status.success(), success, "{out:?}");
        let reply: Value = serde_json::from_slice(&out.stdout).unwrap();
        if success {
            assert_eq!(reply["reproduced"], true);
            assert_eq!(reply["diagnostic"], bundle["diagnostic"]);
        }
        reply
    }
}

impl Drop for Project {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

#[test]
fn both_sessions_reread_images_and_keep_the_last_successful_build_on_failure() {
    let p = Project::new("switch");
    let a = p.cold();
    assert_eq!(a["memories"]["words"]["image"], "CODE");
    assert_eq!(
        a["memories"]["words"]["initial_sha256"],
        "3a103a4e5729ad68c02a678ae39accfbc0ae208096437401b7ceab63cca0622f"
    );
    p.write("code.hex", B);
    let b = p.cold();
    assert_ne!(a, b);
    for legacy in [false, true] {
        let args = if legacy {
            [LOAD, &["--session"]].concat()
        } else {
            vec!["--session-v1"]
        };
        let req = if legacy { r#"{"emit":"ir"}"# } else { V1 };
        p.session(&args, |send| {
            for (text, expected, value, reuse) in [
                (A, &a, 0x34, false),
                (B, &b, 0xcd, false),
                (B, &b, 0xcd, true),
                (A, &a, 0x34, false),
            ] {
                if reuse {
                    p.write("code.hex", BAD);
                    let bad = send(req);
                    assert_eq!(bad["ok"], false);
                    if legacy {
                        assert!(bad["error"]
                            .as_str()
                            .unwrap()
                            .contains("code.hex:2:1: E_IMAGE"));
                    } else {
                        let d = &bad["diagnostic"];
                        assert_eq!(d["code"], "E_IMAGE");
                        assert_eq!(d["primary"]["file"], "code.hex");
                        assert_eq!(d["primary"]["line"], 2);
                        assert_eq!(d["secondary"]["file"], "lookup.xum");
                        assert_eq!(d["secondary"]["line"], 3);
                        let missing = send(r#"{"version":1,"top":"lookup.xum"}"#);
                        assert_eq!(missing["diagnostic"]["code"], "E_IMAGE");
                        assert_eq!(missing["diagnostic"]["primary"]["file"], "lookup.xum");
                    }
                }
                p.write("code.hex", text);
                let r = send(req);
                assert_eq!(r["ok"], true, "{r}");
                assert_eq!(
                    r[if reuse { "reused" } else { "rebuilt" }],
                    json!(["Lookup"])
                );
                let artifacts = if legacy { &r } else { &r["artifacts"] };
                assert_eq!(&artifacts["ir"], expected);
                if !legacy {
                    assert_eq!(r["trace"][0]["after"]["q"], value);
                    assert_eq!(r["plan_reused"], reuse);
                }
            }
        });
    }
}

#[test]
fn capture_binds_logical_names_and_bytes_and_replays_without_the_files() {
    let p = Project::new("snapshot");
    p.write(
        "events",
        r#"{"inputs":{"clk":0,"rst":0,"addr":1}}
{"inputs":{"clk":1,"rst":0,"addr":0},"expect":{"q":0}}"#,
    );
    p.session(&["--session-v1"], |send| {
        let r = send(V1);
        assert_eq!(r["diagnostic"]["code"], "E_MISMATCH", "{r}");
        let bundle = &r["bundle"];
        assert_eq!(bundle["files"].as_array().unwrap().len(), 3);
        let image = &bundle["files"][1];
        assert_eq!(image["path"], "code.hex");
        assert_eq!(image["text"], A);
        assert_eq!(
            image["sha256"],
            "3035a06b22bbd96c69d4824c4a5d7b16919c9c2f5be56308de5bbb89a579da1b"
        );
        p.replay(bundle, true, true);
        p.write("code.hex", B);
        let stale = p.replay(bundle, true, false);
        assert_eq!(stale["diagnostic"]["code"], "E_STALE");
        assert!(stale["diagnostic"]["message"]
            .as_str()
            .unwrap()
            .contains("code.hex"));
        for file in ["lookup.xum", "code.hex", "events"] {
            fs::remove_file(p.0.join(file)).unwrap();
        }
        p.replay(bundle, false, true);
        let mut changed = bundle.clone();
        changed["files"][1]["text"] = json!(B);
        assert_eq!(
            p.replay(&changed, false, false)["diagnostic"]["code"],
            "E_STALE"
        );
        let mut changed = bundle.clone();
        changed["request"]["images"] = json!({"DATA":"code.hex"});
        assert_eq!(
            p.replay(&changed, false, false)["diagnostic"]["code"],
            "E_BUNDLE"
        );
    });
}

#[test]
fn bindings_must_be_explicit_unique_and_distinct_from_other_files() {
    let p = Project::new("bindings");
    p.write("CODE", A);
    p.rejects(&["lookup.xum"], "lookup.xum:3:");
    for bad in [
        "CODE",
        "=a",
        "8CODE=a",
        "C-1=a",
        "é=a",
        "CODE=",
        "CODE=-",
        "CODE=./lookup.xum",
    ] {
        p.rejects(&["lookup.xum", "--image", bad], "E_IMAGE");
    }
    p.rejects(&["lookup.xum", "--image", "CODE=absent"], "absent: E_IO");
    p.rejects(
        &["lookup.xum", "--image", "CODE=absent", "--events", "absent"],
        "E_IMAGE",
    );
    for args in [
        ["--image", "CODE=CODE"],
        ["--image", "DATA=./code.hex"],
        ["--events", "./code.hex"],
        ["--timing", "code.hex"],
        ["--verify-map", "code.hex"],
    ] {
        p.rejects(&[LOAD, &args].concat(), "E_IMAGE");
    }
    #[cfg(unix)]
    fs::hard_link(p.0.join("code.hex"), p.0.join("alt")).unwrap();
    let alias = if cfg!(unix) { "alt" } else { "./code.hex" };
    p.rejects(&[LOAD, &["-o", alias]].concat(), "overwrite input code.hex");
    assert_eq!(fs::read_to_string(p.0.join("code.hex")).unwrap(), A);
    p.session(&["--session-v1"], |send| {
        for invalid in [
            r#"null"#,
            r#"[]"#,
            r#"{"CODE":null}"#,
            r#"{"9":"code.hex"}"#,
            r#"{"CODE":"-"}"#,
            r#"{"CODE":"code.hex","CODE":"CODE"}"#,
            r#"{"CODE":"code.hex","DATA":"./code.hex"}"#,
            r#"{"CODE":"lookup.xum"}"#,
            r#"{"CODE":"./events"}"#,
        ] {
            let r = send(&V1.replace(r#"{"CODE":"code.hex"}"#, invalid));
            assert_eq!(r["diagnostic"]["code"], "E_REQUEST", "{invalid}: {r}");
        }
        let r = send(&V1.replace("code.hex", "absent"));
        assert_eq!(r["diagnostic"]["code"], "E_IO");
        assert_eq!(r["diagnostic"]["primary"]["file"], "absent");
        assert!(r.get("bundle").is_none());
        assert_eq!(send(V1)["ok"], true);
    });
}

#[cfg(unix)]
#[test]
fn verification_detects_new_hard_links_even_if_file_bytes_are_identical() {
    let p = Project::new("alias");
    p.write("code.hex", BAD);
    p.write("other.hex", BAD);
    p.session(&["--session-v1"], |send| {
        let r = send(&V1.replace(
            r#""CODE":"code.hex""#,
            r#""CODE":"code.hex","DATA":"other.hex""#,
        ));
        let bundle = &r["bundle"];
        p.replay(bundle, true, true);
        fs::remove_file(p.0.join("other.hex")).unwrap();
        fs::hard_link(p.0.join("code.hex"), p.0.join("other.hex")).unwrap();
        p.replay(bundle, false, true);
        assert_eq!(
            p.replay(bundle, true, false)["diagnostic"]["code"],
            "E_STALE"
        );
    });
}

#[test]
fn two_bindings_and_known_bits_are_opt_in_on_event_engines() {
    let p = Project::new("events");
    let extra = "rom extra: uint[8] depth 2 init DATA
        port data = read_now(words, addr)
        port second = read_now(extra, addr)
        drive q = data ^ second";
    p.write(
        "lookup.xum",
        &TOP.replace(
            "port data = read_now(words, addr)\n        drive q = data",
            extra,
        ),
    );
    p.write("data.hex", B);
    let out = p
        .xumi()
        .args(LOAD)
        .args([
            "--image",
            "DATA=data.hex",
            "--events",
            "events",
            "--known-bits",
        ])
        .output()
        .unwrap();
    assert!(out.status.success(), "{out:?}");
    let rows: Vec<Value> = serde_json::Deserializer::from_slice(&out.stdout)
        .into_iter::<Value>()
        .map(Result::unwrap)
        .collect();
    assert_eq!(
        rows[0]["after"]["q"],
        json!({"known":255,"value":0x34 ^ 0xcd})
    );
    assert_eq!(rows[1]["events"], 1);
    #[cfg(feature = "llvm-orc")]
    {
        let result = p
            .xumi()
            .args(LOAD)
            .args([
                "--image",
                "DATA=data.hex",
                "--events",
                "events",
                "--known-bits",
                "--engine",
                "orc",
            ])
            .output()
            .unwrap();
        assert!(result.status.success(), "{result:?}");
        let orc: Vec<Value> = serde_json::Deserializer::from_slice(&result.stdout)
            .into_iter::<Value>()
            .map(Result::unwrap)
            .collect();
        assert_eq!(orc[0], rows[0]);
        assert_eq!(orc[1]["engine"], "orc");
    }
    for args in [&[][..], &["--sim", "events"]] {
        p.rejects(
            &[LOAD, &["--known-bits"], args].concat(),
            "--known-bits requires --events",
        );
    }
}
