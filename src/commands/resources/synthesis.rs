//! All paths passed to Yosys are fixed names within a private directory.
//! The compiler has already omitted unreachable definitions.
use super::{cells, file_digest};
use crate::commands::process;
use serde_json::{json, Value};
use std::fs;
use std::path::PathBuf;
use std::process::Command;
use std::time::{Duration, SystemTime};

struct Work(PathBuf);
impl Work {
    fn new() -> Result<Self, String> {
        let stamp = SystemTime::now()
            .duration_since(SystemTime::UNIX_EPOCH)
            .map_err(|e| e.to_string())?;
        let path = std::env::temp_dir().join(format!(
            "xumi-cost-{}-{}",
            std::process::id(),
            stamp.as_nanos()
        ));
        let mut dir = fs::DirBuilder::new();
        #[cfg(unix)]
        {
            use std::os::unix::fs::DirBuilderExt;
            dir.mode(0o700);
        }
        dir.create(&path)
            .map_err(|e| format!("{}: {e}", path.display()))?;
        Ok(Self(path))
    }
}
impl Drop for Work {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

pub(super) struct Yosys {
    exe: PathBuf,
    pub identity: Value,
}

impl Yosys {
    pub(super) fn open(path: &str) -> Result<Self, String> {
        let exe = fs::canonicalize(path).map_err(|e| format!("--yosys {path}: {e}"))?;
        let hash = file_digest(&exe)?;
        let dir = Work::new()?;
        let output = process::checked(
            Command::new(&exe).arg("-V").current_dir(&dir.0),
            Duration::from_secs(15),
        )?;
        let version = String::from_utf8_lossy(&output.stdout);
        if !version.starts_with("Yosys ") {
            return Err(format!("--yosys {path}: invalid Yosys version response"));
        }
        Ok(Self {
            exe,
            identity: json!({"sha256":hash,"version":version.trim()}),
        })
    }

    pub(super) fn verify(&self) -> Result<(), String> {
        if self.identity["sha256"] != file_digest(&self.exe)? {
            return Err("E_CHANGED: Yosys binary changed during synthesis".into());
        }
        Ok(())
    }

    pub(super) fn measure(
        &self,
        target: &str,
        rtl: &str,
        report: &Value,
        map: &Value,
    ) -> Result<Value, String> {
        let read = match target {
            "sv" => "read_verilog -sv dut",
            "v" => "read_verilog dut",
            _ => "read_rtlil dut",
        };
        let start = format!("{read}; hierarchy -check -auto-top");
        let collect = match target {
            "sv" | "v" => "opt; memory_share; memory_collect; opt_clean",
            _ => "select *",
        };
        let inspect=format!("{start}; proc; check -assert; flatten; {collect}; check -assert; write_json cells.json");
        let checks =
            "check -assert; scc -expect 0; select -assert-none t:$mem*; write_json cells.json";
        let command = format!("{start}; synth -flatten -noabc; {checks}");
        let hierarchy = format!("{start}; synth -noabc; {checks}");
        let top = map["definitions"][report["top"].as_str().unwrap()][target]["name"]
            .as_str()
            .ok_or("missing Yosys module name")?
            .trim()
            .trim_start_matches('\\');
        let mut warnings = vec![];
        // A fresh design is needed: after memory_share/collect, synth can
        // produce a different result even after an in-process restore.
        let mut run = |phase: &str, script: &str| -> Result<cells::Netlist, String> {
            let dir = Work::new()?;
            let dut = dir.0.join("dut");
            fs::write(&dut, rtl).map_err(|e| e.to_string())?;
            let output = process::checked(
                Command::new(&self.exe)
                    .args(["-q", "-p", script])
                    .current_dir(&dir.0),
                Duration::from_secs(120),
            )
            .map_err(|e| format!("{target} {phase}: {e}"))?;
            warnings.extend(
                String::from_utf8_lossy(&output.stderr)
                    .lines()
                    .map(|l| format!("{phase}: {l}")),
            );
            if fs::read(&dut).map_err(|e| e.to_string())? != rtl.as_bytes() {
                return Err(format!("{target} {phase}: input changed"));
            }
            let bytes = fs::read(dir.0.join("cells.json"))
                .map_err(|e| format!("{target} {phase}: missing netlist: {e}"))?;
            serde_json::from_slice(&bytes)
                .map_err(|e| format!("{target} {phase}: invalid netlist: {e}"))
        };
        let raw = run("inspect", &inspect)?.flat(top)?.raw(report, target)?;
        let mapped = run("synth", &command)?
            .flat(top)?
            .mapped(&report["estimate"])?;
        let local = cells::hierarchy(&run("hierarchy", &hierarchy)?, map, target)?;
        Ok(
            json!({"top":top,"command":command,"inspect_command":inspect,
            "hierarchy_command":hierarchy,"warnings":warnings,"raw":raw,"mapped":mapped,"hierarchy":local}),
        )
    }
}
