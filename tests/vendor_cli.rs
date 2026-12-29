//! The two-file v1 lock and digests are from the first real stage20e SHA-1
//! commit. Replaying it needs neither a Git installation nor the repository.
use serde_json::{json, Value};
use std::{fs, path::PathBuf, process::Command};

const REV: &str = "fea97bb6a13e38e110d17ba130668581bec3bc0d";
const INDEX: &str = "57200646e2ae915d8539bcdb19801dadcadd13468e5f3de9859fe47edc6fe457";
const LEAF: &str = "89d75376fa7d4b4930ef34c857cf811af8748dbedc7d1d0df01ad1026d386243";

struct Project(PathBuf);
impl Drop for Project {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

#[test]
fn offline_restores_only_the_locked_files() {
    let root = std::env::temp_dir().join(format!("xdl vendor {}", std::process::id()));
    fs::create_dir(&root).unwrap();
    let _project = Project(root.clone());
    let run = |args: &[&str], error: Option<&str>| {
        let output = Command::new(env!("CARGO_BIN_EXE_xdl"))
            .env_clear()
            .current_dir(&root)
            .args(["vendor", "vendor.toml", "--cache", "cache"])
            .args(args)
            .output()
            .unwrap();
        if let Some(code) = error {
            assert_eq!(output.status.code(), Some(1), "{output:?}");
            assert!(output.stdout.is_empty());
            let info: Value = serde_json::from_slice(&output.stderr).unwrap();
            assert_eq!(info["code"], code, "{info}");
            return info;
        }
        assert!(output.status.success(), "{output:?}");
        serde_json::from_slice(&output.stdout).unwrap()
    };
    fs::write(
        root.join("xdl.toml"),
        "[libraries]\n\"common.math\" = \"vendor/math/math.xdl\"\n",
    )
    .unwrap();
    fs::write(
        root.join("vendor.toml"),
        format!(
            r#"version = 1
[[source]]
name = "math"
git = "../repo"
rev = "{REV}"
files = ["math.xdl", "impl/Op.xdl"]
libraries = {{ "common.math" = "math.xdl" }}
"#
        ),
    )
    .unwrap();
    run(&[], Some("E_VENDOR_LOCK"));
    let lock = json!({
        "format": "xdl-vendor-v1",
        "record_sha256": "ca373e1590f745c1c542b5ca5d1888acb8b93558e8401d48f7fe90e6da43b639",
        "sha256": {"math/impl/Op.xdl": LEAF, "math/math.xdl": INDEX},
        "sources": {"math": {
            "files": ["impl/Op.xdl","math.xdl"], "git": "../repo",
            "libraries": {"common.math":"math.xdl"}, "rev": REV
        }}
    });
    fs::write(root.join("vendor.lock"), format!("{lock:#}\n")).unwrap();
    let cache = root.join("cache");
    fs::create_dir(&cache).unwrap();
    fs::write(
        cache.join(INDEX),
        "library Math { export Op from \"impl/Op.xdl\" }\n",
    )
    .unwrap();
    run(&["--offline"], Some("E_VENDOR_CACHE"));
    assert!(!root.join("vendor").exists());
    let leaf = "module Op(in x: bit, out q: bit) { drive q = !x }\n";
    fs::write(cache.join(LEAF), leaf).unwrap();
    assert_eq!(
        run(&[], None),
        json!({
            "action":"offline", "files":2, "format":"xdl-vendor-result-v1", "installed":true,
            "libraries":{"common.math":"vendor/math/math.xdl"},
            "lock_sha256":"46b4c64685fcb0ebdec8d9574bf7e571b065f6287bbfbd6d078fe9190a08371b"
        })
    );
    assert_eq!(run(&["--offline"], None)["installed"], false);
    let path = root.join("vendor/math/impl/Op.xdl");
    assert_eq!(fs::read_to_string(&path).unwrap(), leaf);
    fs::write(&path, "local edit").unwrap();
    run(&[], Some("E_VENDOR_DIRTY"));
    assert_eq!(fs::read_to_string(&path).unwrap(), "local edit");
    assert_eq!(fs::read_to_string(cache.join(LEAF)).unwrap(), leaf);
}
