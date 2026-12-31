//! Lower one or two update streams and R independent readers to ordinary Xumi.
//! Each generated file is compiled before the package becomes visible.
mod design;

use crate::extensions::output::{output_error, Staging};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::{fs, path::Path, process::ExitCode};

const HELP: &str = "Usage: xumi memory generate PLAN.toml --out DIR [--check]
Write MODULE.xum and MODULE.json in a new directory. --check compares both.
PLAN keys: module, depth (wide rows), read_width, write_width, mask_grain (bits),
readers, writers, policy. Widths must nest exactly. For one writer, use single
(one reader) or replicate (several). For two, use arbitrate, banked (even/odd
rows, depth >= 2), or parallel (ownership per grain).
Port zero occupies the low bits. Writes commit only when granted; reads sample
the previous value on rising clk. Synchronous high rst keeps memory contents.";

#[derive(Clone, Copy, Debug, Deserialize, Serialize, PartialEq)]
#[serde(rename_all = "lowercase")]
pub(super) enum Policy {
    Parallel,
    Arbitrate,
    Banked,
    Single,
    Replicate,
}

#[derive(Clone, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Plan {
    pub(super) module: String,
    pub(super) depth: usize,
    pub(super) read_width: usize,
    pub(super) write_width: usize,
    pub(super) mask_grain: usize,
    pub(super) readers: usize,
    pub(super) writers: usize,
    pub(super) policy: Policy,
}

impl Plan {
    pub(super) fn width(&self) -> usize {
        self.read_width.max(self.write_width)
    }

    // Each reader owns one copy of all the banks. Parallel writers have
    // full replicas; interleaved writers have complementary half-depth banks.
    fn banks(&self) -> usize {
        match self.policy {
            Policy::Banked | Policy::Parallel => 2,
            _ => 1,
        }
    }

    fn bank_depth(&self, bank: usize) -> usize {
        match (self.policy, bank) {
            (Policy::Banked, 0) => self.depth.div_ceil(2),
            (Policy::Banked, 1) => self.depth / 2,
            _ => self.depth,
        }
    }

    fn parse(text: &str) -> Result<Self, String> {
        let plan: Self = toml::from_str(text).map_err(|e| e.to_string())?;
        plan.validate()?;
        Ok(plan)
    }

    pub(super) fn validate(&self) -> Result<(), String> {
        if !xumi::syntax::module_name(&format!("module {}", self.module))
            .is_ok_and(|name| name.text == self.module)
        {
            return Err(format!("invalid module name: {:?}", self.module));
        }
        match self.policy {
            Policy::Single | Policy::Replicate if self.writers != 1 => {
                return Err(format!(
                    "one-writer policy requires writers = 1, got {}",
                    self.writers
                ));
            }
            Policy::Single if self.readers != 1 => return Err("single requires readers = 1".into()),
            Policy::Replicate if self.readers < 2 => {
                return Err("replicate requires readers >= 2".into())
            }
            Policy::Banked if self.depth < 2 => return Err("banked requires depth >= 2".into()),
            Policy::Parallel | Policy::Banked | Policy::Arbitrate if self.writers != 2 => {
                return Err(format!(
                    "two-writer policy requires writers = 2, got {}",
                    self.writers
                ));
            }
            _ => (),
        }
        for (key, n) in [
            ("depth", self.depth),
            ("readers", self.readers),
            ("read_width", self.read_width),
            ("write_width", self.write_width),
            ("mask_grain", self.mask_grain),
        ] {
            if n == 0 {
                return Err(format!("{key} must be positive"));
            }
        }
        let (w, narrow) = (self.width(), self.read_width.min(self.write_width));
        if !w.is_multiple_of(narrow) || !narrow.is_multiple_of(self.mask_grain) {
            return Err(format!(
                "widths must be nested multiples of mask_grain: widths {w}/{narrow}, grain {}",
                self.mask_grain
            ));
        }
        // Bound the actual input and output buses before expanding the banks.
        // A wide reader need not fit twice on a narrower pair of write ports.
        if self.depth.checked_mul(w).is_none()
            || self
                .read_width
                .checked_mul(self.readers)
                .is_none_or(|n| n > 1 << 20)
            || self.write_width > (1 << 20) / self.writers
            || self.readers > 65536
            || (self.policy == Policy::Parallel && self.depth > 65536)
        {
            return Err(
                "E_LIMIT: memory size, aggregate width or static expansion exceeds Xumi budget"
                    .into(),
            );
        }
        Ok(())
    }

    pub(super) fn source(&self) -> String {
        design::render(self, false)
    }

    pub(super) fn paired_source(&self) -> String {
        design::render(self, true)
    }

    pub(super) fn contract(&self) -> Value {
        let mut banks = Vec::new();
        let width = self.width();
        // Reset gates requests in the wrapper, not the RAMs themselves.
        let control = json!({"domain":"local","clock":"clk","edge":"Rising",
            "reset":null,"active_high":false,"reset_mode":"Sync"});
        for bank in 0..self.banks() {
            for reader in 0..self.readers {
                banks.push(json!({
                    "path": format!("{}.bank_{bank}_{reader}",self.module),
                    "width":width,"depth":self.bank_depth(bank),"word":{"type":format!("uint[{width}]")},
                    "read":{"control":control,"mode":"read_old","latency":1},
                    "write":{"control":control,"mask_bits":width}
                }));
            }
        }
        json!({"format":"xumi-memory-contract-v1","top":self.module,"banks":banks})
    }

    pub(super) fn build(&self, paired: bool) -> Result<(String, xumi::ir::Design), String> {
        let source = if paired {
            self.paired_source()
        } else {
            self.source()
        };
        if source.len() > 4 << 20 {
            return Err("E_LIMIT: generated Xumi exceeds 4 MiB".into());
        }
        let top = format!("{}.xum", self.module);
        let design = xumi::compile(&top, &source, &Default::default()).map_err(|e| {
            format!(
                "{top}:{}:{}: {}: {}",
                e.at.line, e.at.column, e.code, e.message
            )
        })?;
        Ok((source, design))
    }

    pub(super) fn files(&self, source: String) -> [(String, String); 2] {
        [
            (format!("{}.xum", self.module), source),
            (
                format!("{}.json", self.module),
                format!("{:#}\n", self.contract()),
            ),
        ]
    }

    fn generate(&self, out: &Path, check: bool) -> Result<Value, String> {
        let (source, _) = self.build(false)?;
        let files = self.files(source);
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
        let count = self.readers * self.banks();
        let rows: usize = (0..self.banks()).map(|b| self.bank_depth(b)).sum();
        Ok(
            json!({"format":"xumi-memory-plan-v1","top":self.module,"policy":self.policy,
            "banks":count, "ram_bits":(rows as u128)*self.width() as u128*self.readers as u128,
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
