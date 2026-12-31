//! Contract validation is native; actual simulator checks use explicit tool paths.
use serde_json::{json, Value};
use std::fs;
use std::path::PathBuf;
use std::process::{Command, Output};

struct Work(PathBuf);

impl Work {
    fn new() -> Self {
        let root = std::env::temp_dir().join(format!(
            "replay {} {}",
            std::process::id(),
            std::thread::current().name().unwrap()
        ));
        fs::create_dir(&root).unwrap();
        Self(root)
    }

    fn replay(&self) -> Command {
        let mut cmd = Command::new(env!("CARGO_BIN_EXE_xumi"));
        cmd.current_dir(&self.0).args([
            "replay",
            "plan",
            "--netlist",
            "net.json",
            "--vectors",
            "events",
        ]);
        cmd
    }
}

impl Drop for Work {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

fn rejected(output: Output, reason: &str) {
    assert_eq!(output.status.code(), Some(2), "{output:?}");
    assert!(output.stdout.is_empty());
    let err = String::from_utf8_lossy(&output.stderr);
    assert!(
        err.starts_with("E_REPLAY:") && err.contains(reason),
        "{err}"
    );
}

#[test]
fn reject_ambiguous_or_executable_contracts_without_invoking_a_tool() {
    let work = Work::new();
    let input = include_str!("../experiments/stage135replay/contract.json");
    rejected(work.replay().output().unwrap(), "missing --yosys");
    for (from, to, reason) in [
        (r#""clk": 1"#, r#""clk": 1, "clk": 1"#, "duplicate key clk"),
        (
            "Tagged\",",
            "Tagged; quit\",",
            "invalid replay format or top",
        ),
        (r#""tag_q": 1"#, r#""clk": 1"#, "duplicate port"),
        ("rising", "high", "invalid clock"),
        ("LabTagged.v", "../LabTagged.v", "invalid model file"),
        ("\"warmup\": 0", "\"warmup\": 10", "invalid event coverage"),
    ] {
        fs::write(work.0.join("plan"), input.replace(from, to)).unwrap();
        let result = work
            .replay()
            .args([
                "--yosys",
                "absent",
                "--iverilog",
                "absent",
                "--vvp",
                "absent",
            ])
            .output()
            .unwrap();
        rejected(result, reason);
    }
}

#[test]
#[ignore = "set XUMI_YOSYS, XUMI_IVERILOG and XUMI_VVP to actual tool paths"]
fn mapped_simultaneous_edges_and_overlapping_lsb_links() {
    let dir = Work::new();
    let tool = |name| {
        PathBuf::from(std::env::var_os(name).unwrap())
            .canonicalize()
            .unwrap()
    };
    let yosys = tool("XUMI_YOSYS");
    let iverilog = tool("XUMI_IVERILOG");
    let vvp = tool("XUMI_VVP");
    let run = || {
        dir.replay()
            .arg("--yosys")
            .arg(&yosys)
            .arg("--iverilog")
            .arg(&iverilog)
            .arg("--vvp")
            .arg(&vvp)
            .output()
            .unwrap()
    };
    fs::write(
        dir.0.join("dut.v"),
        "module Sample(input rise,fall,input [64:0] d,output reg [64:0] q,output reg pulse);
        always @(posedge rise) q <= d;
        always @(negedge fall) pulse <= d[0];
    endmodule",
    )
    .unwrap();
    let status = Command::new(&yosys).current_dir(&dir.0).args(["-qp",
        "read_verilog dut.v; hierarchy -check -top Sample; proc; check -assert; write_json net.json"]).status().unwrap();
    assert!(status.success());
    let net: Value = serde_json::from_slice(&fs::read(dir.0.join("net.json")).unwrap()).unwrap();
    let cells = net["modules"]["Sample"]["cells"].as_object().unwrap();
    let (name, _) = cells
        .iter()
        .find(|(_, cell)| cell["connections"]["D"].as_array().unwrap().len() == 65)
        .unwrap();
    let vectors = r#"{"inputs":{"rise":0,"fall":1,"d":18446744073709551617},"expect":{"q":null,"pulse":"x"}}
{"inputs":{"rise":1,"fall":0,"d":18446744073709551617},"expect":{"q":18446744073709551617,"pulse":1}}
{"inputs":{"rise":0,"fall":1,"d":0},"expect":{"q":18446744073709551617,"pulse":1}}
{"inputs":{"rise":1,"fall":1,"d":0},"expect":{"q":0,"pulse":1}}
"#;
    let mut plan = json!({"format":"xumi-replay-v1","top":"Sample","inputs":{"rise":1,"fall":1,"d":65},
        "outputs":{"q":65,"pulse":1},"cells":{"$dff":2},"clocks":{"rise":"rising","fall":"falling"},
        "links":[["d",format!("{name}.D")],[format!("{name}.D[64]"),"d[64]"]],"events":4,"warmup":0});
    let write_plan = |plan: &Value| fs::write(dir.0.join("plan"), plan.to_string()).unwrap();
    write_plan(&plan);
    rejected(run(), "duplicate link");
    plan["links"].as_array_mut().unwrap().pop();
    write_plan(&plan);
    let events = dir.0.join("events");
    fs::write(&events, vectors.replacen("18446744073709551617", "0", 1)).unwrap();
    rejected(run(), "event 2: data changed on active edge");
    fs::write(
        &events,
        vectors.replacen("18446744073709551617", "36893488147419103232", 1),
    )
    .unwrap();
    rejected(run(), "event 1: invalid 65-bit value");
    fs::write(&events, vectors).unwrap();
    let output = run();
    assert!(output.status.success(), "{output:?}");
    let report: Value = serde_json::from_slice(&output.stdout).unwrap();
    assert_eq!(report["cells"], plan["cells"]);
    assert_eq!(report["checked"], 4);
    assert_eq!(report["pins"]["checked"], 1);
    assert_eq!(report["clocks"]["fall"]["checked"], 1);
    assert_eq!(report["clocks"]["rise"]["checked"], 2);
}
