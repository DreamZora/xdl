//! Use real task declarations without granting access to EDA executables.
//! Actual boardless builds are exercised by experiments/stage175/check.sh.
use serde_json::Value;
use std::fs;
use std::path::PathBuf;
use std::process::{Command, Output};

const TASK: &str = "ice40.hx8k:route";
const PROJECT: &[&str] = &["--project", "project/xumi.toml", "--config", "split"];

struct Workspace(PathBuf);

impl Workspace {
    fn new(label: &str) -> Self {
        let root = std::env::temp_dir().join(format!("physical {label} {}", std::process::id()));
        fs::create_dir(&root).unwrap();
        for (source, dest) in [
            ("extensions/ice40/boardless/hx8k", "target"),
            ("examples/mapping", "project"),
        ] {
            let dir = root.join(dest);
            fs::create_dir(&dir).unwrap();
            for entry in fs::read_dir(source).unwrap() {
                let file = entry.unwrap();
                if file.file_type().unwrap().is_file() {
                    fs::copy(file.path(), dir.join(file.file_name())).unwrap();
                }
            }
        }
        Self(root)
    }

    fn call(&self, args: &[&str]) -> Output {
        Command::new(env!("CARGO_BIN_EXE_xumi"))
            .current_dir(&self.0)
            .env_clear()
            .args(args)
            .output()
            .unwrap()
    }

    fn ok(&self, args: &[&str]) -> Value {
        let result = self.call(args);
        assert!(result.status.success(), "{args:?}: {result:?}");
        serde_json::from_slice(&result.stdout).unwrap()
    }

    fn reject(&self, args: &[&str], expected: &str) {
        let result = self.call(args);
        assert_eq!(result.status.code(), Some(1), "{args:?}: {result:?}");
        assert!(result.stdout.is_empty(), "{args:?}: {result:?}");
        let msg = String::from_utf8(result.stderr).unwrap();
        assert!(msg.contains(expected), "{args:?}: {msg}");
        assert!(!self.0.join("out").exists());
    }

    fn lock(&self) {
        self.ok(&[
            "extensions",
            "--extension",
            "target",
            "--write-lock",
            "task.lock",
        ]);
    }
}

impl Drop for Workspace {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

#[test]
fn plan_reuses_the_selected_project_without_running_the_task() {
    let work = Workspace::new("plan");
    let plan = ["physical", "plan", TASK, "--extension", "target"];
    let split = [&plan[..], PROJECT].concat();
    let report = work.ok(&[
        &split[..],
        &["--part", "hx8k", "--package", "ct256", "--require", "image"],
    ]
    .concat());
    assert_eq!(report["status"], "blocked");
    assert_eq!(report["lock_status"], "unchecked");
    let selected = &report["selected"];
    assert_eq!(selected["task"], TASK);
    assert_eq!(selected["part"], "hx8k");
    assert_eq!(selected["package"], "ct256");
    assert_eq!(selected["device"], "lattice.ice40");
    assert_eq!(selected["primitive"], "ice40.hx");
    assert_eq!(selected["toolchain"], "yosys.nextpnr.icestorm");
    assert_eq!(report["provides"]["synthesis"], "mapped.json");
    assert_eq!(report["provides"]["route"], "route.asc");
    assert_eq!(report["provides"]["image"], "route.bin");
    let missing = report["missing"].as_array().unwrap();
    for item in ["tool:yosys", "input:bench", "input:model"] {
        assert!(missing.iter().any(|s| s == item), "{item}: {report}");
    }
    assert!(!missing
        .iter()
        .any(|s| s == "input:source" || s == "artifact:image"));
    assert_eq!(report["project"]["config"], "split");
    let identity = &report["project"]["identity"];
    assert!(identity.is_string());
    let shared = work.ok(&[
        &plan[..],
        &["--project", "project/xumi.toml", "--config", "shared"],
    ]
    .concat());
    assert_ne!(shared["project"]["identity"], *identity);
    let timing = work.0.join("project/right.xumt");
    let original = fs::read_to_string(&timing).unwrap();
    fs::write(&timing, format!("// changed\n{original}")).unwrap();
    assert_ne!(work.ok(&split)["project"]["identity"], *identity);
    fs::write(timing, original).unwrap();
    assert_eq!(work.ok(&split)["project"]["identity"], *identity);
    assert_eq!(fs::read_dir(&work.0).unwrap().count(), 2);
}

#[test]
fn target_selection_and_lock_cannot_replace_authorization() {
    let work = Workspace::new("locked");
    work.lock();
    let plan = [
        "physical",
        "plan",
        TASK,
        "--extension",
        "target",
        "--locked",
        "task.lock",
    ];
    let wrong = work.ok(&[
        &plan[..],
        &[
            "--part",
            "hx1k",
            "--package",
            "tq144",
            "--require",
            "unknown",
        ],
    ]
    .concat());
    assert_eq!(wrong["status"], "blocked");
    assert_eq!(wrong["lock_status"], "checked");
    for item in ["part:hx1k", "package:tq144", "artifact:unknown"] {
        assert!(
            wrong["missing"]
                .as_array()
                .unwrap()
                .iter()
                .any(|s| s == item),
            "{item}: {wrong}"
        );
    }
    let build = [
        "physical",
        "crosscheck",
        TASK,
        "--extension",
        "target",
        "--out",
        "out",
    ];
    work.reject(
        &[&build[..], &["--locked", "task.lock"]].concat(),
        "E_TRUST",
    );
    work.reject(&[&build[..], &["--trust"]].concat(), "E_LOCK");
    let ready = [&build[..], &["--locked", "task.lock", "--trust"]].concat();
    work.reject(&ready, "E_PHYSICAL_MISSING");
    // Changing a referenced profile, not just package.toml, stales the lock.
    let profile = work.0.join("target/physical.toml");
    let original = fs::read_to_string(&profile).unwrap();
    fs::write(&profile, format!("{original}\n# unreviewed\n")).unwrap();
    work.reject(&plan, "E_LOCK");
    work.reject(&ready, "E_LOCK");
    fs::write(profile, original).unwrap();
    assert_eq!(work.ok(&plan)["lock_status"], "checked");
    fs::write(work.0.join("runner"), "#!/bin/sh\nexit 0\n").unwrap();
    work.reject(&[&plan[..], &["--tool", "yosys=runner"]].concat(), "E_TOOL");
}

#[test]
fn planning_rejects_mixed_inputs_execution_flags_and_indirect_tasks() {
    let work = Workspace::new("scope");
    let plan = ["physical", "plan", TASK, "--extension", "target"];
    for invalid in [&["--trust"][..], &["--out", "out"], &["--check"]] {
        work.reject(&[&plan[..], invalid].concat(), "E_REQUEST");
    }
    work.reject(&[&plan[..], &["--config", "split"]].concat(), "E_PROJECT");
    for invalid in [
        ["--input", "source=project/TraceTop.xum"],
        ["--lib", "project/TraceLane.xum"],
        ["-P", "RIGHT_STEP=1"],
        ["--image", "DATA=sample.hex"],
    ] {
        work.reject(&[&plan[..], PROJECT, &invalid].concat(), "E_PROJECT");
    }
    let owner = work.0.join("owner");
    fs::create_dir(&owner).unwrap();
    fs::write(
        owner.join("package.toml"),
        r#"schema=2
name="owner"
version="1.0.0"
[dependencies]
"ice40.hx8k"="../target"
"#,
    )
    .unwrap();
    work.reject(
        &["physical", "plan", TASK, "--extension", "owner"],
        "private task",
    );
    let nested = r#"schema=2
name="owner"
version="1.0.0"
[[tasks.nested.steps]]
tool="xumi"
args=["physical","crosscheck","ice40.hx8k:route","--trust","--out","out"]
"#;
    fs::write(owner.join("package.toml"), nested).unwrap();
    work.reject(&["extensions", "--extension", "owner"], "E_EXTENSION");
    work.reject(
        &[
            "physical",
            "plan",
            "lab.mask:check",
            "--extension",
            concat!(
                env!("CARGO_MANIFEST_DIR"),
                "/experiments/stage133packages/recipe"
            ),
        ],
        "E_PHYSICAL_PROFILE",
    );
}
