//! The formatter's preview, check and write modes use the same native command.
use std::fs;
use std::io::Write;
use std::path::PathBuf;
use std::process::{Command, Output, Stdio};

struct Workspace(PathBuf);

impl Workspace {
    fn new(case: &str) -> Self {
        let dir = std::env::temp_dir().join(format!("xumi-fmt-{case}-{}", std::process::id()));
        fs::create_dir(&dir).unwrap();
        Self(dir)
    }

    fn put(&self, name: &str, text: &str) -> String {
        let path = self.0.join(name);
        fs::write(&path, text).unwrap();
        path.into_os_string().into_string().unwrap()
    }
}

impl Drop for Workspace {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

fn run(args: &[&str], input: &str, code: i32) -> Output {
    let mut child = Command::new(env!("CARGO_BIN_EXE_xumi"))
        .env_clear()
        .args(args)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .unwrap();
    child
        .stdin
        .take()
        .unwrap()
        .write_all(input.as_bytes())
        .unwrap();
    let result = child.wait_with_output().unwrap();
    assert_eq!(result.status.code(), Some(code), "{result:?}");
    result
}

fn fmt(args: &[&str], input: &str, code: i32) -> Output {
    run(&[&["editor", "fmt"][..], args].concat(), input, code)
}

#[test]
fn preserve_tokens_crlf_and_comment_text() {
    let raw = concat!(
        "import A from \"📂//one two.xum\"\r\n",
        "fn less(x:sint[5])->bit{\r\n",
        "return x< -1?1:0// 😀 }   \r\n}\n",
        "const A=$uint_bits(W-1)\nconnect a->u[0].a\n",
        "output y relative rising(clk) min - 0.5ns max+ 1_000ps",
    );
    let nice = concat!(
        "import A from \"📂//one two.xum\"\r\n",
        "fn less(x: sint[5]) -> bit {\r\n",
        "    return x < -1 ? 1 : 0 // 😀 }   \r\n}\n",
        "const A = $uint_bits(W - 1)\nconnect a -> u[0].a\n",
        "output y relative rising(clk) min -0.5ns max +1_000ps",
    );
    assert_eq!(fmt(&[], raw, 0).stdout, nice.as_bytes());
    assert!(fmt(&["--check", "-"], raw, 1).stdout.is_empty());
    assert!(fmt(&["--check"], nice, 0).stdout.is_empty());
    assert_eq!(fmt(&[], "a - > b", 0).stdout, b"a - > b");
    for broken in ["(! =)", "{]", "m\r", "\"open", "a(\n"] {
        assert!(fmt(&["--check"], broken, 2).stdout.is_empty());
    }
    assert!(fmt(&["--write"], "", 2).stdout.is_empty());
}

const RAW: &str = "module X(in x:bit,out q:bit){\r\ndrive q=!x//😀  \r\n}";
const NICE: &str = "module X(in x: bit, out q: bit) {\r\n    drive q = !x //😀  \r\n}";

#[test]
fn checked_write_preserves_behavior_and_refuses_bad_sources() {
    let files = Workspace::new("write");
    let file = files.put("模块.xum", RAW);
    assert_eq!(fmt(&[&file], "", 0).stdout, NICE.as_bytes());
    fmt(&["--check", &file], "", 1);
    assert_eq!(fs::read_to_string(&file).unwrap(), RAW);
    let vectors = r#"{"inputs":{"x":0},"expect":{"q":1}}
{"inputs":{"x":1},"expect":{"q":0}}"#;
    let replay = || run(&[&file, "--sim", "-"], vectors, 0).stdout;
    let before = replay();
    assert!(fmt(&["--write", &file], "", 0).stdout.is_empty());
    assert_eq!(fs::read_to_string(&file).unwrap(), NICE);
    assert_eq!(replay(), before);
    fmt(&["--check", &file], "", 0);
    fmt(&["--check", "--write", &file], "", 2);
    let broken = RAW.replace("!x", "missing");
    fs::write(&file, &broken).unwrap();
    let error = fmt(&["--write", &file], "", 2);
    assert!(String::from_utf8_lossy(&error.stderr).contains("E_NAME"));
    assert_eq!(fs::read_to_string(&file).unwrap(), broken);
    assert_eq!(fs::read_dir(&files.0).unwrap().count(), 1);
}

#[cfg(unix)]
#[test]
fn guard_aliases_permissions_and_unchanged_files() {
    use std::os::unix::fs::{symlink, MetadataExt, PermissionsExt};
    let files = Workspace::new("identity");
    let file = files.put("x.xum", RAW);
    let alias = files.0.join("alias.xum");
    symlink(&file, &alias).unwrap();
    fmt(&["--write", alias.to_str().unwrap()], "", 2);
    fs::remove_file(&alias).unwrap();
    fs::hard_link(&file, &alias).unwrap();
    fmt(&["--write", &file], "", 2);
    fs::remove_file(&alias).unwrap();
    fs::set_permissions(&file, fs::Permissions::from_mode(0o444)).unwrap();
    fmt(&["--write", &file], "", 2);
    assert_eq!(fs::read_to_string(&file).unwrap(), RAW);
    fs::set_permissions(&file, fs::Permissions::from_mode(0o640)).unwrap();
    fmt(&["--write", &file], "", 0);
    let info = fs::metadata(&file).unwrap();
    assert_eq!(info.mode() & 0o777, 0o640);
    fmt(&["--write", &file], "", 0);
    assert_eq!(fs::metadata(&file).unwrap().ino(), info.ino());
}

#[test]
fn project_checks_timing_and_only_instantiated_modules() {
    let files = Workspace::new("project");
    let manifest = files.put(
        "xumi.toml",
        r#"version=1
top="sample_stage"
source="sample_stage.xum"
libs=["unused.xum"]
timing=["clock.xumt"]
"#,
    );
    files.put(
        "sample_stage.xum",
        include_str!("../experiments/stage124/ports/sample_stage.xum"),
    );
    let unused = files.put("unused.xum", RAW);
    let clock = files.put("clock.xumt", "timing for sample_stage{\nclock clk=10ns\n}");
    fmt(&["--write", &clock], "", 2);
    fmt(&["--write", &clock, "--project", &manifest], "", 0);
    assert_eq!(
        fs::read_to_string(&clock).unwrap(),
        "timing for sample_stage {\n    clock clk = 10ns\n}"
    );
    fmt(&["--write", &unused, "--project", &manifest], "", 2);
    assert_eq!(fs::read_to_string(&unused).unwrap(), RAW);
}
