//! Lower two update streams and R independent readers to ordinary XDL.
//! Each generated file is compiled before the package becomes visible.
mod design;

use crate::extensions::output::{output_error, Staging};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::{fs, path::Path, process::ExitCode};

const HELP: &str = "Usage: xdl memory generate PLAN.toml --out DIR [--check]
Write MODULE.xdl and MODULE.json in a new directory. --check compares both.
PLAN keys: module, depth (wide rows), read_width, write_width, mask_grain (bits),
readers, writers (2), policy (parallel or arbitrate). Widths must nest exactly.
Port zero occupies the low bits. Writes commit only when granted; reads sample
the previous value on rising clk. Synchronous high rst keeps memory contents.";

#[derive(Deserialize, Serialize, PartialEq)]
#[serde(rename_all = "lowercase")]
enum Policy {
    Parallel,
    Arbitrate,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Plan {
    module: String,
    depth: usize,
    read_width: usize,
    write_width: usize,
    mask_grain: usize,
    readers: usize,
    writers: usize,
    policy: Policy,
}

impl Plan {
    fn width(&self) -> usize {
        self.read_width.max(self.write_width)
    }

    fn copies(&self) -> usize {
        if self.policy == Policy::Parallel {
            2
        } else {
            1
        }
    }

    fn parse(text: &str) -> Result<Self, String> {
        let plan: Self = toml::from_str(text).map_err(|e| e.to_string())?;
        if !xdl::syntax::module_name(&format!("module {}", plan.module))
            .is_ok_and(|name| name.text == plan.module)
        {
            return Err(format!("invalid module name: {:?}", plan.module));
        }
        if plan.writers != 2 {
            return Err(format!(
                "two-writer policy requires writers = 2, got {}",
                plan.writers
            ));
        }
        for (key, n) in [
            ("depth", plan.depth),
            ("readers", plan.readers),
            ("read_width", plan.read_width),
            ("write_width", plan.write_width),
            ("mask_grain", plan.mask_grain),
        ] {
            if n == 0 {
                return Err(format!("{key} must be positive"));
            }
        }
        let (w, narrow) = (plan.width(), plan.read_width.min(plan.write_width));
        if !w.is_multiple_of(narrow) || !narrow.is_multiple_of(plan.mask_grain) {
            return Err(format!(
                "widths must be nested multiples of mask_grain: widths {w}/{narrow}, grain {}",
                plan.mask_grain
            ));
        }
        // Bound the actual input and output buses before expanding the banks.
        // A wide reader need not fit twice on a narrower pair of write ports.
        if plan.depth.checked_mul(w).is_none()
            || plan
                .read_width
                .checked_mul(plan.readers)
                .is_none_or(|n| n > 1 << 20)
            || plan.write_width > 1 << 19
            || plan.readers > 65536
            || (plan.copies() == 2 && plan.depth > 65536)
        {
            return Err(
                "E_LIMIT: memory size, aggregate width or static expansion exceeds XDL budget"
                    .into(),
            );
        }
        Ok(plan)
    }

    fn contract(&self) -> Value {
        let mut banks = Vec::new();
        let width = self.width();
        // Reset gates requests in the wrapper, not the RAMs themselves.
        let control = json!({"domain":"local","clock":"clk","edge":"Rising",
            "reset":null,"active_high":false,"reset_mode":"Sync"});
        for writer in 0..self.copies() {
            for reader in 0..self.readers {
                banks.push(json!({
                    "path": format!("{}.bank_{writer}_{reader}",self.module),
                    "width":width,"depth":self.depth,"word":{"type":format!("uint[{width}]")},
                    "read":{"control":control,"mode":"read_old","latency":1},
                    "write":{"control":control,"mask_bits":width}
                }));
            }
        }
        json!({"format":"xdl-memory-contract-v1","top":self.module,"banks":banks})
    }

    fn generate(&self, out: &Path, check: bool) -> Result<Value, String> {
        let source = design::render(self);
        if source.len() > 4 << 20 {
            return Err("E_LIMIT: generated XDL exceeds 4 MiB".into());
        }
        let top = format!("{}.xdl", self.module);
        xdl::compile(&top, &source, &Default::default()).map_err(|e| {
            format!(
                "{top}:{}:{}: {}: {}",
                e.at.line, e.at.column, e.code, e.message
            )
        })?;
        let inventory =
            serde_json::to_string_pretty(&self.contract()).map_err(|e| e.to_string())?;
        let files = [
            (top, source),
            (format!("{}.json", self.module), inventory + "\n"),
        ];
        if check {
            for (name, text) in files {
                let path = out.join(name);
                let got = fs::read(&path).map_err(|e| format!("{}: {e}", path.display()))?;
                if got != text.as_bytes() {
                    return Err(format!("stale {}", path.display()));
                }
            }
        } else {
            let stage = Staging::new(out)?;
            for (name, text) in files {
                fs::write(stage.products.join(name), text).map_err(output_error)?;
            }
            stage.publish()?;
        }
        let count = self.readers * self.copies();
        Ok(
            json!({"format":"xdl-memory-plan-v1","top":self.module,"policy":self.policy,
            "banks":count, "ram_bits":(self.depth as u128)*self.width() as u128*count as u128,
            "status": if check {"checked"} else {"generated"}}),
        )
    }
}

pub(super) fn run(mut args: impl Iterator<Item = String>) -> Result<ExitCode, String> {
    let mut source = None;
    let mut out = None;
    let mut check = false;
    while let Some(arg) = args.next() {
        match arg.as_str() {
            "-h" | "--help" => {
                println!("{HELP}");
                return Ok(ExitCode::SUCCESS);
            }
            "--out" if out.is_none() => {
                out = Some(
                    args.next()
                        .filter(|s| !s.starts_with('-') && !s.is_empty())
                        .ok_or(HELP)?,
                )
            }
            "--check" if !check => check = true,
            name if source.is_none() && !name.starts_with('-') => source = Some(arg),
            _ => return Err(format!("unexpected {arg}\n{HELP}")),
        }
    }
    let (Some(path), Some(out)) = (source, out) else {
        return Err(HELP.into());
    };
    let text = crate::read_source(&path)?;
    let report = Plan::parse(&text)
        .and_then(|p| p.generate(Path::new(&out), check))
        .map_err(|e| format!("{path}: E_MEMORY_PLAN: {e}"))?;
    crate::deliver(report, None, std::iter::empty())
}
