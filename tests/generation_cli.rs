//! Exercise publication, recovery and coordinate lookup through the shipped commands.
use serde_json::{json, Value};
use std::fs;
use std::path::PathBuf;
use std::process::{Command, Output};

struct Project(PathBuf);

impl Project {
    fn new(name: &str) -> Self {
        let path =
            std::env::temp_dir().join(format!("xumi generation {name} {}", std::process::id()));
        fs::create_dir(&path).unwrap();
        Self(path)
    }

    fn write(&self, name: &str, text: &str) {
        fs::write(self.0.join(name), text).unwrap();
    }

    fn read(&self, name: &str) -> String {
        fs::read_to_string(self.0.join(name)).unwrap()
    }

    fn run(&self, args: &[&str]) -> Output {
        Command::new(env!("CARGO_BIN_EXE_xumi"))
            .current_dir(&self.0)
            .args(args)
            .output()
            .unwrap()
    }

    fn ok(&self, args: &[&str]) -> Value {
        let result = self.run(args);
        assert!(
            result.status.success(),
            "{args:?}: {}",
            String::from_utf8_lossy(&result.stderr)
        );
        serde_json::from_slice(&result.stdout).unwrap()
    }

    fn error(&self, args: &[&str], code: &str) -> String {
        let result = self.run(args);
        let msg = String::from_utf8(result.stderr).unwrap();
        assert_eq!(result.status.code(), Some(1), "{args:?}: {msg}");
        assert!(
            result.stdout.is_empty() && msg.contains(code),
            "{args:?}: expected {code}, got {msg}"
        );
        msg
    }
}

impl Drop for Project {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

#[test]
fn branches_bind_statically_but_only_selected_neighbors_are_evaluated() {
    let p = Project::new("axes");
    p.write("a.in", "// ${skip}\r\n#param N = 1\r\n#for r in 2\n#for c in N + r\n#if (c + 1 < N+r)\n${r * (N+1) + c} -> ${r}_${c[+1]}\n#else\n${r}_${c} end\n#end\n#end\n#end");
    let args = ["expand", "a.in", "-P", "N=2", "-o", "out dir/a.xum"];
    assert_eq!(p.ok(&args)["lines"], 6);
    assert_eq!(
        p.read("out dir/a.xum"),
        "// ${skip}\n0 -> 0_1\n0_1 end\n3 -> 1_1\n4 -> 1_2\n1_2 end\n"
    );
    let site = p.ok(&["topology", "out dir/a.xum", "6"]);
    assert_eq!(
        site,
        json!({"template":"a.in","axes":["r","c"],"coordinate":[1,2],"role":"line_8","line":8,"start":6,"end":6})
    );
    p.error(&[&args[..], &["-P", "N=3"]].concat(), "E_PARAM");
    p.error(&["expand", "a.in", "-P", "X=1", "-o", "a.xum"], "E_PARAM");
    p.error(&["expand", "missing.in", "-o", "a.xum"], "missing.in: E_IO");
    p.error(&["topology", "out dir/a.xum", "7"], "E_ORIGIN");
    p.error(&["topology", "out dir/a.xum", "0"], "E_ORIGIN");
}

#[test]
fn invalid_static_programs_fail_before_publication() {
    let p = Project::new("reject");
    for (text, code) in [
        ("#for i in 0\na\n#end", "E_STATIC"),
        ("#for i in 2\n${i[+1]}\n#end", "E_INDEX"),
        ("#for i in 2\n${i[-1]}\n#end", "E_INDEX"),
        ("#param A=2\n${A[+1]}", "E_INDEX"),
        ("#if 1 == 0\n${signal}\n#end", "E_STATIC"),
        ("#for i in 2\n#for i in 1\na\n#end\n#end", "E_STATIC"),
        ("#for i in 1\n#end\n${i}", "E_STATIC"),
        ("#param N=1\n#param N=3", "E_PARAM"),
        ("#if 1\na\n#end", "E_EXPR"),
        ("#if 1 < 2 < 3\na\n#end", "E_EXPR"),
        ("#if 1 < 2\na", "E_TEMPLATE"),
        ("${__import__(name)}", "E_EXPR"),
        ("${1 ** 31}", "E_EXPR"),
        ("${1 < 2}", "E_EXPR"),
        ("${1-2+2}", "E_STATIC"),
        ("${2147483647 + 1}", "E_STATIC"),
        ("${n", "E_TEMPLATE"),
        ("a\u{2028}b", "E_TEMPLATE"),
        ("#for i in 4097\na\n#end", "E_QUOTA"),
        ("#for i in 4096\n#for j in 4096\n#end\n#end", "E_QUOTA"),
        (
            &format!("#for i in 4096\n{}\n#end", "a".repeat(1025)),
            "E_QUOTA",
        ),
        (&format!("${{{}1}}", "1+".repeat(33)), "E_QUOTA"),
        (&"a".repeat((1 << 20) + 1), "E_QUOTA"),
    ] {
        p.write("a.in", text);
        let msg = p.error(&["expand", "a.in", "-o", "a.xum"], code);
        assert!(msg.starts_with("a.in:"), "{msg}");
        assert!(!p.0.join("a.xum").exists());
    }
}

#[test]
fn failed_compile_keeps_the_checked_pair_and_maps_the_whole_cycle() {
    let p = Project::new("loop");
    p.write(
        "Ring.xum.in",
        include_str!("../experiments/stage47a/Ring.xum.in"),
    );
    p.write(
        "Invert.xum",
        include_str!("../experiments/stage47a/Invert.xum"),
    );
    let args = [
        "expand",
        "Ring.xum.in",
        "-o",
        "Ring.xum",
        "--lib",
        "Invert.xum",
    ];
    assert_eq!(p.ok(&args)["compiled"], true);
    let msg = p.error(&[&args[..], &["-P", "CLOSE=1"]].concat(), "E_COMB_LOOP");
    for site in [
        "Ring.xum.in:12 [i=2]",
        "Ring.xum.in:12 [i=1]",
        "Ring.xum.in:9 [i=0]",
    ] {
        assert!(msg.contains(site), "{msg}");
    }
    let check = [&args[..], &["--check"]].concat();
    p.ok(&check);
    p.error(&[&check[..], &["-P", "N=4"]].concat(), "E_STALE");
    let mut map: Value = serde_json::from_str(&p.read("Ring.xum.json")).unwrap();
    map["spans"][2]["coordinate"] = json!([9]);
    p.write("Ring.xum.json", &map.to_string());
    p.error(&check, "E_STALE");
    p.error(&["topology", "Ring.xum", "3"], "E_STALE");
    p.ok(&args);
    p.ok(&check);
    p.write("Ring.xum.in", "manually changed");
    p.error(&["topology", "Ring.xum", "1"], "E_STALE");
    p.write("Ring.xum", "manual");
    p.error(&args, "E_OUTPUT");
    assert_eq!(p.read("Ring.xum"), "manual");
}

#[test]
fn layouts_reverse_elements_not_bits_and_full_indices_need_no_fallback() {
    let p = Project::new("layout");
    let plan = r#"
[layout.tail]
lengths = [4, 3, 1]
width = 8
offset = 5
first = "msb"
signal = "x"
[index.addr]
signal = "slot"
bits = 2
[[emit]]
role = "slice"
coordinate = [1,0]
text = "${cols} ${lo} ${cell}\n${packed}\n${valid} ${pick}"
expr.cols = {op="columns",layout="tail",row=1}
expr.lo = {op="lsb",layout="tail",row=2,column=0}
expr.cell = {op="at",layout="tail",row=1,column=0}
expr.packed = {op="pack",items=["x","y","z"]}
expr.valid = {op="valid",index="addr",count=4}
expr.pick = {op="select",index="addr",items=["a","b","c","d"]}
"#;
    let args = ["topology", "generate", "plan.toml", "-o", "bus.xum"];
    p.write("plan.toml", plan);
    p.ok(&args);
    assert_eq!(p.read("bus.xum"), "3 5 slice(x, 36, 29)\ncat(cat(z, y), x)\n1 slot == 0 ? a : slot == 1 ? b : slot == 2 ? c : d\n");
    let site = p.ok(&["topology", "bus.xum", "2"]);
    assert_eq!(site["coordinate"], json!([1, 0]));
    assert_eq!(site["start"], 1);
    assert_eq!(site["end"], 3);
    for (old, new, code) in [
        ("3, 1]", "0, 1]", "E_SHAPE"),
        ("3, 1]", "true, 1]", "E_SHAPE"),
        ("msb", "native", "E_ORDER"),
        ("slot", "slot + 1", "E_SIGNAL"),
        ("row=1,column=0", "row=1,column=3", "E_INDEX"),
        ("bits = 2", "bits = 1", "E_INDEX"),
        ("\"c\",\"d\"", "\"c\"", "E_DEFAULT"),
        (
            "[[emit]]",
            "[[emit]]\nrole='slice'\ncoordinate=[1,0]\ntext='x'\n[[emit]]",
            "E_DUPLICATE",
        ),
    ] {
        p.write("plan.toml", &plan.replace(old, new));
        p.error(&args, code);
    }
    p.write("plan.toml", plan);
    p.ok(&[&args[..], &["--check"]].concat());
}

#[test]
fn one_checked_table_drives_both_the_design_and_its_software_constants() {
    let p = Project::new("table");
    let config = "N = 2\nOFFSET = [0x20, 0xffffffe0]\n";
    p.write("values.toml", config);
    let common = "#param N\n#param OFFSET[N]\n#for i in N\n#require OFFSET[i] % 32 == 0\n#end\n";
    p.write(
        "bank.in",
        &format!("{common}module bank(out q: uint[32]) {{ drive q = ${{OFFSET[N-1]}} }}\n"),
    );
    p.write(
        "api.in",
        &format!("{common}#for i in N\n##define START_${{i}} ${{OFFSET[i]}}u\n#end"),
    );
    let headers = [
        "expand",
        "api.in",
        "--config",
        "values.toml",
        "-o",
        "bank.h",
    ];
    let design = [
        "expand",
        "bank.in",
        "--config",
        "values.toml",
        "-o",
        "bank.xum",
        "--compile",
    ];
    p.ok(&headers);
    p.ok(&design);
    assert_eq!(
        p.read("bank.h"),
        "#define START_0 32u\n#define START_1 4294967264u\n"
    );
    assert!(p.read("bank.xum").contains("drive q = 4294967264"));
    let site = p.ok(&["topology", "bank.h", "2"]);
    assert_eq!(site["coordinate"], json!([1]));
    p.error(&[&headers[..], &["--compile"]].concat(), "E_OUTPUT");
    p.error(&[&headers[..], &["-P", "N=1"]].concat(), "E_PARAM");
    p.error(&[&headers[..], &["-P", "OFFSET=1"]].concat(), "E_PARAM");
    p.write("values.toml", "N=2\nOFFSET=[32,65]");
    let msg = p.error(&design, "E_REQUIRE");
    assert!(msg.contains("bank.in:4:") && msg.contains("i=1"), "{msg}");
    p.write("values.toml", "N=2\nOFFSET=[32,64]");
    p.error(&[&headers[..], &["--check"]].concat(), "E_STALE");
    p.write("values.toml", config);
    p.ok(&[&design[..], &["--check"]].concat());
    p.ok(&[&headers[..], &["--check"]].concat());
}

#[test]
fn reject_bad_columns_and_static_arithmetic_before_writing() {
    let p = Project::new("column");
    let args = ["expand", "in", "--config", "params.toml", "-o", "a.h"];
    p.write("in", "#param C[1]\n${C[0]}");
    for data in [
        "",
        "C=0",
        "C=[]",
        "C=[-1]",
        "C=[0,1]",
        "C=[4294967296]",
        "C=[0]\nx=0",
    ] {
        p.write("params.toml", data);
        p.error(&args, "E_PARAM");
    }
    p.write("params.toml", "C=[4294967295]");
    for (expr, code) in [
        ("C[]", "E_EXPR"),
        ("C[1]", "E_INDEX"),
        ("C[0] % 0", "E_STATIC"),
        ("C[0] * C[0]", "E_STATIC"),
    ] {
        p.write("in", &format!("#param C[1]\n${{{expr}}}"));
        p.error(&args, code);
    }
    assert!(!p.0.join("a.h").exists());
}
