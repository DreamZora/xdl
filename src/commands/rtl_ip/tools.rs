use super::{contract::identifier, Args, Contract, Params, Port, Ports};
use crate::commands::process;
use serde_json::Value;
use std::{fs, path::PathBuf, process::Command, time::Duration};

pub(super) struct Work<'a> {
    pub dir: PathBuf,
    pub files: Vec<String>,
    pub args: &'a Args,
}

impl Drop for Work<'_> {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.dir);
    }
}

impl<'a> Work<'a> {
    pub fn new(args: &'a Args, sources: &[Vec<u8>]) -> Result<Self, String> {
        let dir = std::env::temp_dir().join(format!(
            "xumi-ip-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap_or_default()
                .as_nanos()
        ));
        let mut builder = fs::DirBuilder::new();
        #[cfg(unix)]
        {
            use std::os::unix::fs::DirBuilderExt;
            builder.mode(0o700);
        }
        builder
            .create(&dir)
            .map_err(|e| format!("{}: E_IO: {e}", dir.display()))?;
        let mut work = Self {
            dir,
            files: Vec::new(),
            args,
        };
        for (i, bytes) in sources.iter().enumerate() {
            let name = format!("ip{i}.sv");
            work.write(&name, bytes)?;
            work.files.push(name);
        }
        Ok(work)
    }

    pub fn write(&self, name: &str, bytes: impl AsRef<[u8]>) -> Result<(), String> {
        fs::write(self.dir.join(name), bytes).map_err(|e| format!("{name}: E_IO: {e}"))
    }

    pub fn invoke(&self, tool: &str, flags: &[&str]) -> Result<String, String> {
        let output = process::checked(
            Command::new(tool).current_dir(&self.dir).args(flags),
            Duration::from_secs(60),
        )?;
        let stderr = String::from_utf8_lossy(&output.stderr);
        if stderr.to_ascii_lowercase().contains("warning:") && tool != self.args.yosys {
            return Err(format!("E_TOOL: {tool}: {stderr}"));
        }
        Ok(String::from_utf8_lossy(&output.stdout).into_owned())
    }

    fn yosys(&self, script: &str) -> Result<(), String> {
        self.write(
            "run.ys",
            format!(
                "read_verilog -defer -sv {}\n{script}\n",
                self.files.join(" ")
            ),
        )?;
        self.invoke(&self.args.yosys, &["-q", "-E", "inputs.mk", "-s", "run.ys"])?;
        Ok(())
    }

    pub fn inspect(&self, cfg: &Contract, requested: &Params) -> Result<Ip, String> {
        let module = &cfg.module;
        let options = parameters(requested);
        self.yosys(&format!("hierarchy -simcheck -top {module}{options}\nproc\nflatten\ncheck -assert\nwrite_json interface.json"))
            .map_err(|e| if e.contains("defparam") { format!("E_PARAM: {module} {requested:?}: {e}") } else {e})?;
        // Check the elaborator's actual read set before synthesis adds
        // Yosys' own technology files. Do not certify an unlocked include.
        let deps = fs::read_to_string(self.dir.join("inputs.mk"))
            .map_err(|e| format!("E_TOOL: inputs.mk: {e}"))?;
        let inputs = deps
            .strip_prefix("interface.json:")
            .ok_or("E_TOOL: malformed dependency list")?;
        for file in inputs.split_ascii_whitespace() {
            if file != "run.ys" && !self.files.iter().any(|name| name == file) {
                return Err(format!("E_LOCK: undeclared RTL input {file:?}"));
            }
        }
        let data = fs::read(self.dir.join("interface.json"))
            .map_err(|e| format!("E_TOOL: interface.json: {e}"))?;
        let mut design: Value =
            serde_json::from_slice(&data).map_err(|e| format!("E_TOOL: interface.json: {e}"))?;
        let unit = design["modules"]
            .get_mut(module)
            .ok_or_else(|| format!("E_MODEL: missing {module}"))?
            .take();
        if unit["attributes"].get("blackbox").is_some() {
            return Err(format!(
                "E_MODEL: {module} has no executable implementation"
            ));
        }
        let mut resolved = Params::new();
        for (name, bits) in unit["parameter_default_values"]
            .as_object()
            .into_iter()
            .flatten()
        {
            identifier(name)?;
            let value = bits
                .as_str()
                .filter(|s| s.bytes().all(|b| matches!(b, b'0' | b'1')))
                .and_then(|s| i32::from_str_radix(s, 2).ok())
                .ok_or_else(|| {
                    format!("E_PARAM: {module}.{name} is not a known unsigned 31-bit integer")
                })?;
            resolved.insert(name.clone(), value);
        }
        for (name, value) in requested {
            if resolved.get(name) != Some(value) {
                return Err(format!(
                    "E_PARAM: {module}.{name} requested {value}, got {:?}",
                    resolved.get(name)
                ));
            }
        }
        if (self.args.source.is_some() || cfg.parameters.is_some()) && requested != &resolved {
            return Err(format!(
                "E_PARAM: {module} expected {requested:?}, got {resolved:?}"
            ));
        }
        let mut ports = Ports::new();
        for (name, raw) in unit["ports"]
            .as_object()
            .ok_or("E_PORT: no RTL interface")?
        {
            identifier(name)?;
            let direction = raw["direction"].as_str().unwrap_or_default();
            if !matches!(direction, "input" | "output")
                || raw["offset"].as_i64().unwrap_or(0) != 0
                || raw["upto"].as_u64().unwrap_or(0) != 0
            {
                return Err(format!(
                    "E_PORT: {module}.{name} requires input/output with descending zero-based bits"
                ));
            }
            let width = raw["bits"]
                .as_array()
                .filter(|b| !b.is_empty())
                .ok_or("E_PORT: missing RTL bits")?
                .len();
            ports.insert(
                name.clone(),
                Port {
                    direction: direction.into(),
                    width,
                    signed: raw["signed"] == 1,
                },
            );
        }
        cfg.check_ports(&ports)?;
        Ok(Ip {
            unit,
            ports,
            params: resolved,
            creator: design["creator"].take(),
        })
    }

    pub fn synthesize(
        &self,
        top: &str,
        overrides: &Params,
        bound: Option<&str>,
    ) -> Result<(), String> {
        identifier(top)?;
        let mut script = String::new();
        if let Some(text) = bound {
            self.write("bound.v", text)?;
            script.push_str("read_verilog -defer bound.v\n");
        }
        script.push_str(&format!("hierarchy -simcheck -top {top}{}\nsynth -flatten -top {top}\ncheck -assert\nwrite_verilog -noattr net.v",parameters(overrides)));
        self.yosys(&script)
    }
}

fn parameters(requested: &Params) -> String {
    requested
        .iter()
        .map(|(k, v)| format!(" -chparam {k} {v}"))
        .collect()
}

pub(super) struct Ip {
    pub unit: Value,
    pub ports: Ports,
    pub params: Params,
    pub creator: Value,
}

impl Ip {
    /// Validate the actual flattened implementation, not just its port names.
    pub fn validate_cells(&self, clock: Option<&str>) -> Result<(), String> {
        let clock = clock.map(|pin| &self.unit["ports"][pin]["bits"]);
        for cell in self.unit["cells"]
            .as_object()
            .ok_or("E_MODEL: missing flattened cells")?
            .values()
        {
            let kind = cell["type"].as_str().ok_or("E_MODEL: missing cell type")?;
            let lower = kind.to_ascii_lowercase();
            if [
                "latch", "mem", "assume", "any", "allconst", "allseq", "tribuf",
            ]
            .iter()
            .any(|k| lower.contains(k))
            {
                return Err(format!("E_MODEL: unsupported cell {kind}"));
            }
            let mut clock_pin = "";
            if lower.contains("ff") {
                clock_pin = match kind {
                    "$dff" | "$sdff" | "$dffe" | "$sdffe"
                        if cell["parameters"]["CLK_POLARITY"] == "1" =>
                    {
                        "CLK"
                    }
                    "$_DFF_P_" | "$_SDFF_PP0_" | "$_SDFF_PP1_" | "$_SDFF_PN0_" | "$_SDFF_PN1_" => {
                        "C"
                    }
                    _ => "",
                };
                if clock_pin.is_empty() || clock != Some(&cell["connections"][clock_pin]) {
                    return Err(format!("E_MODEL: unsupported clock or cell {kind}"));
                }
            }
            for (pin, bits) in cell["connections"]
                .as_object()
                .ok_or("E_MODEL: missing cell connections")?
            {
                for bit in bits.as_array().ok_or("E_MODEL: missing cell bits")? {
                    if pin != clock_pin && clock.is_some_and(|clk| &clk[0] == bit) {
                        return Err(format!("E_MODEL: clock used as data on {kind}.{pin}"));
                    }
                    if bit == "x" || bit == "z" {
                        return Err(format!(
                            "E_MODEL: undefined bit in two-state model {kind}.{pin}"
                        ));
                    }
                }
            }
        }
        Ok(())
    }
}
