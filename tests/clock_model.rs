//! Preparation and input diagnostics need no EDA. The package fixture checks
//! both the functional and OpenSTA views with real external tools.
use serde_json::Value;
use std::fs;
use std::path::Path;
use std::process::Command;

#[test]
fn output_views_share_the_receiver_clock_and_reject_stale_inputs() {
    let work = std::env::temp_dir().join(format!("xumi clock model {}", std::process::id()));
    fs::create_dir(&work).unwrap();
    for file in ["Slow.xum", "Delay.xum", "double.toml"] {
        fs::copy(Path::new("examples/stage54pll").join(file), work.join(file)).unwrap();
    }
    let project = work.join("double.toml");
    let original = fs::read_to_string(&project).unwrap();
    let run = |action: &str| {
        Command::new(env!("CARGO_BIN_EXE_xumi"))
            .env_clear()
            .arg("clock_model")
            .arg(&project)
            .args([
                "--primitive",
                "extensions/lab/pll_native/primitive.toml",
                action,
            ])
            .arg(work.join("out"))
            .output()
            .unwrap()
    };
    for (before, after, code) in [
        ("multiply = 2", "multiply = 0", "E_PARAMETER"),
        ("multiply = 2", "multiply = 3", "E_RATE"),
        ("0011\"", "001\"", "E_SAMPLES"),
        (
            "clock_owner = \"adapter\"",
            "clock_owner = \"both\"",
            "E_CLOCK_OWNER",
        ),
    ] {
        fs::write(&project, original.replace(before, after)).unwrap();
        let result = run("--out");
        assert!(
            !result.status.success() && String::from_utf8_lossy(&result.stderr).contains(code),
            "{result:?}"
        );
        assert!(!work.join("out").exists());
    }
    fs::write(&project, original).unwrap();
    let result = run("--out");
    assert!(result.status.success(), "{result:?}");
    let pair: Value = serde_json::from_slice(&result.stdout).unwrap();
    assert_eq!(pair["primary"]["period_ps"], 25000);
    assert_eq!(pair["generated"]["period_ps"], 12500);
    assert_eq!(pair["generated"]["pin"], "multiply_clock/FAST");
    for name in ["pins.v", "wrapper.v"] {
        let text = fs::read_to_string(work.join("out").join(name)).unwrap();
        assert!(text.contains(".pulse(fast)") && text.contains(".FAST(fast)"));
        assert_eq!(text.contains(".MULTIPLY(2)"), name == "wrapper.v");
    }
    let sink = work.join("Delay.xum");
    fs::write(
        &sink,
        fs::read_to_string(&sink).unwrap() + "\n// edited since simulation\n",
    )
    .unwrap();
    let result = run("--verify");
    assert!(
        !result.status.success()
            && String::from_utf8_lossy(&result.stderr).contains("E_STALE_MODEL"),
        "{result:?}"
    );
    fs::remove_dir_all(work).unwrap();
}
