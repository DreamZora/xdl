//! Offline replay of a two-file Xumi v1 lock. The values below come from a
//! real Git fixture containing exactly the index and leaf written into the cache.
use serde_json::{json, Value};
use std::{fs, path::PathBuf, process::Command};

const REV: &str = "51edcac301352e77e9c7af0e4a0b371ec6ad2779";
const INDEX: &str = "cf250e6f328f2d877e346a556f206486ebdee45a2b933ca4c646b35e7454f1fc";
const LEAF: &str = "89d75376fa7d4b4930ef34c857cf811af8748dbedc7d1d0df01ad1026d386243";

struct Project(PathBuf);
impl Drop for Project {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

#[test]
fn offline_restores_only_the_locked_files() {
    let root = std::env::temp_dir().join(format!("xumi vendor {}", std::process::id()));
    fs::create_dir(&root).unwrap();
    let _project = Project(root.clone());
    let run = |args: &[&str], error: Option<&str>| {
        let output = Command::new(env!("CARGO_BIN_EXE_xumi"))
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
        root.join("xumi.toml"),
        "[libraries]\n\"common.math\" = \"vendor/math/math.xum\"\n",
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
files = ["math.xum", "impl/Op.xum"]
libraries = {{ "common.math" = "math.xum" }}
"#
        ),
    )
    .unwrap();
    run(&[], Some("E_VENDOR_LOCK"));
    let lock = json!({
        "format": "xumi-vendor-v1",
        "record_sha256": "0b032913f23cfc5895d7603031a178aba187fd87afb0f4e1d6a822c39029c0b4",
        "sha256": {"math/impl/Op.xum": LEAF, "math/math.xum": INDEX},
        "sources": {"math": {
            "files": ["impl/Op.xum","math.xum"], "git": "../repo",
            "libraries": {"common.math":"math.xum"}, "rev": REV
        }}
    });
    fs::write(root.join("vendor.lock"), format!("{lock:#}\n")).unwrap();
    let cache = root.join("cache");
    fs::create_dir(&cache).unwrap();
    fs::write(
        cache.join(INDEX),
        "library Math { export Op from \"impl/Op.xum\" }\n",
    )
    .unwrap();
    run(&["--offline"], Some("E_VENDOR_CACHE"));
    assert!(!root.join("vendor").exists());
    let leaf = "module Op(in x: bit, out q: bit) { drive q = !x }\n";
    fs::write(cache.join(LEAF), leaf).unwrap();
    assert_eq!(
        run(&[], None),
        json!({
            "action":"offline", "files":2, "format":"xumi-vendor-result-v1", "installed":true,
            "libraries":{"common.math":"vendor/math/math.xum"},
            "lock_sha256":"f85bc29eb6140525755b0773229c21bb7b7f4f91dc1deb1f96e830fdb36657be"
        })
    );
    assert_eq!(run(&["--offline"], None)["installed"], false);
    let path = root.join("vendor/math/impl/Op.xum");
    assert_eq!(fs::read_to_string(&path).unwrap(), leaf);
    fs::write(&path, "local edit").unwrap();
    run(&[], Some("E_VENDOR_DIRTY"));
    assert_eq!(fs::read_to_string(&path).unwrap(), "local edit");
    assert_eq!(fs::read_to_string(cache.join(LEAF)).unwrap(), leaf);
}
