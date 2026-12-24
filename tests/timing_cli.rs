use serde_json::Value;
use std::fs;
use std::process::{Command, Output};

const BLINK: &str = "examples/blink/next.xdl";
const BOARD: &str = "examples/timing/board50.xdlt";
const FAST: &str = "examples/timing/board100.xdlt";

fn command() -> Command {
    let mut cmd = Command::new(env!("CARGO_BIN_EXE_xdl"));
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
    let error = failure(run(&["--timing", "absent.xdlt"]), "E_TIMING_FILE");
    assert!(error.contains("absent.xdlt"));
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
    let dir = std::env::temp_dir().join(format!("xdl-timing-cli-{}", std::process::id()));
    fs::create_dir(&dir).unwrap();
    let run = |options: &[&str]| {
        command()
            .current_dir(&dir)
            .args(["top.xdl", "--emit", "timing"])
            .args(options)
            .output()
            .unwrap()
    };
    fs::copy(BLINK, dir.join("top.xdl")).unwrap();
    fs::copy(BOARD, dir.join("top.xdlt")).unwrap();
    let out = run(&[]);
    assert!(out.status.success(), "{out:?}");
    let report: Value = serde_json::from_slice(&out.stdout).unwrap();
    assert_eq!(report["clocks"], serde_json::json!([]));

    let out = run(&["--timing", "top.xdlt", "-o", "report.json"]);
    assert!(out.status.success() && out.stdout.is_empty(), "{out:?}");
    let report: Value =
        serde_json::from_slice(&fs::read(dir.join("report.json")).unwrap()).unwrap();
    assert_eq!(report["clocks"][0]["period_ns"], "20");

    let out = run(&["--timing", "top.xdlt", "--timing", "./top.xdlt"]);
    assert!(out.status.success(), "{out:?}");
    let aliases: Value = serde_json::from_slice(&out.stdout).unwrap();
    assert_eq!(aliases["clocks"][0]["sources"].as_array().unwrap().len(), 1);
    assert_eq!(aliases["requirements"].as_array().unwrap().len(), 1);

    let protected = |name| {
        failure(
            run(&["--timing", "top.xdlt", "-o", name]),
            "overwrite input",
        );
    };
    protected("top.xdl");
    protected("./top.xdlt");
    #[cfg(unix)]
    {
        fs::hard_link(dir.join("top.xdlt"), dir.join("alias")).unwrap();
        protected("alias");
        std::os::unix::fs::symlink("top.xdl", dir.join("redirect")).unwrap();
        protected("redirect");
    }
    for (copy, original) in [("top.xdl", BLINK), ("top.xdlt", BOARD)] {
        assert_eq!(
            fs::read(dir.join(copy)).unwrap(),
            fs::read(original).unwrap()
        );
    }
    fs::write(
        dir.join("bad.xdlt"),
        "timing for Blink {
  clock clk =
}",
    )
    .unwrap();
    let error = failure(
        run(&["--timing", "bad.xdlt", "-o", "report.json"]),
        "bad.xdlt:",
    );
    assert!(error.starts_with("bad.xdlt:"), "{error}");
    assert_eq!(
        serde_json::from_slice::<Value>(&fs::read(dir.join("report.json")).unwrap()).unwrap(),
        report
    );
    fs::remove_dir_all(dir).unwrap();
}
