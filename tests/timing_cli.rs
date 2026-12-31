use serde_json::Value;
use std::fs;
use std::process::{Command, Output};

const BLINK: &str = "examples/blink/next.xum";
const BOARD: &str = "examples/timing/board50.xumt";
const FAST: &str = "examples/timing/board100.xumt";

fn command() -> Command {
    let mut cmd = Command::new(env!("CARGO_BIN_EXE_xumi"));
    cmd.env_clear();
    cmd
}

fn run(args: &[&str]) -> Output {
    command().arg(BLINK).args(args).output().unwrap()
}

fn failure(output: Output, code: &str) -> String {
    assert_eq!(output.status.code(), Some(1), "{output:?}");
    assert!(output.stdout.is_empty(), "{output:?}");
    let error = String::from_utf8(output.stderr).unwrap();
    assert!(error.contains(code), "{error}");
    error
}

#[test]
fn timing_is_a_separate_json_target() {
    for option in ["--sim-rtl", "--no-source-comments"] {
        failure(run(&["--emit", "timing", option]), option);
    }
    for mode in ["--sim", "--events"] {
        failure(run(&["--emit", "timing", mode, "-"]), mode);
    }
    failure(run(&["--timing"]), "--timing");
    let error = failure(run(&["--timing", "absent.xumt"]), "E_TIMING_FILE");
    assert!(error.contains("absent.xumt"));
}

#[test]
fn every_output_and_replay_mode_checks_files_first() {
    for args in [
        &[][..],
        &["--emit", "ir"],
        &["--emit", "timing"],
        &["--emit", "sv"],
        &["--emit", "rtl"],
        &["--emit", "v"],
        &["--sim", "absent.jsonl"],
        &["--events", "absent.jsonl"],
    ] {
        let out = command()
            .args([BLINK, "--timing", FAST])
            .args(args)
            .output()
            .unwrap();
        let error = failure(out, "E_TIMING_CONFLICT");
        assert!(error.starts_with(&format!("{FAST}:3:")), "{error}");
    }
}

#[test]
fn conflicts_do_not_depend_on_file_order() {
    let reject = |a: &str, b: &str| {
        let out = run(&["--timing", a, "--timing", b]);
        failure(out, "E_TIMING_CONFLICT")
    };
    let diagnostic = reject(BOARD, FAST);
    assert!(
        diagnostic.contains(BOARD) && diagnostic.contains(FAST),
        "{diagnostic}"
    );
    assert_eq!(diagnostic, reject(FAST, BOARD));
}

#[test]
fn repeated_selection_of_one_file_preserves_one_source() {
    let out = run(&["--timing", BOARD, "--timing", BOARD, "--emit", "timing"]);
    assert!(out.status.success(), "{out:?}");
    let report: Value = serde_json::from_slice(&out.stdout).unwrap();
    let sources = report["clocks"][0]["sources"].as_array().unwrap();
    assert_eq!(sources.len(), 1);
    assert_eq!(sources[0]["file"], BOARD);
}

#[test]
fn explicit_files_only_and_output_does_not_truncate_inputs() {
    let dir = std::env::temp_dir().join(format!("xumi-timing-cli-{}", std::process::id()));
    fs::create_dir(&dir).unwrap();
    let run = |options: &[&str]| {
        command()
            .current_dir(&dir)
            .args(["top.xum", "--emit", "timing"])
            .args(options)
            .output()
            .unwrap()
    };
    fs::copy(BLINK, dir.join("top.xum")).unwrap();
    fs::copy(BOARD, dir.join("top.xumt")).unwrap();
    let out = run(&[]);
    assert!(out.status.success(), "{out:?}");
    let report: Value = serde_json::from_slice(&out.stdout).unwrap();
    assert_eq!(report["clocks"], serde_json::json!([]));

    let out = run(&["--timing", "top.xumt", "-o", "report.json"]);
    assert!(out.status.success() && out.stdout.is_empty(), "{out:?}");
    let report: Value =
        serde_json::from_slice(&fs::read(dir.join("report.json")).unwrap()).unwrap();
    assert_eq!(report["clocks"][0]["period_ns"], "20");

    let out = run(&["--timing", "top.xumt", "--timing", "./top.xumt"]);
    assert!(out.status.success(), "{out:?}");
    let aliases: Value = serde_json::from_slice(&out.stdout).unwrap();
    assert_eq!(aliases["clocks"][0]["sources"].as_array().unwrap().len(), 1);
    assert_eq!(aliases["requirements"].as_array().unwrap().len(), 1);

    let protected = |name| {
        failure(
            run(&["--timing", "top.xumt", "-o", name]),
            "overwrite input",
        );
    };
    protected("top.xum");
    protected("./top.xumt");
    #[cfg(unix)]
    {
        fs::hard_link(dir.join("top.xumt"), dir.join("alias")).unwrap();
        protected("alias");
        std::os::unix::fs::symlink("top.xum", dir.join("redirect")).unwrap();
        protected("redirect");
    }
    for (copy, original) in [("top.xum", BLINK), ("top.xumt", BOARD)] {
        assert_eq!(
            fs::read(dir.join(copy)).unwrap(),
            fs::read(original).unwrap()
        );
    }
    fs::write(
        dir.join("bad.xumt"),
        "timing for Blink {
  clock clk =
}",
    )
    .unwrap();
    let error = failure(
        run(&["--timing", "bad.xumt", "-o", "report.json"]),
        "bad.xumt:",
    );
    assert!(error.starts_with("bad.xumt:"), "{error}");
    assert_eq!(
        serde_json::from_slice::<Value>(&fs::read(dir.join("report.json")).unwrap()).unwrap(),
        report
    );
    fs::remove_dir_all(dir).unwrap();
}
