//! Command dispatch. The ASC adapter owns the original v1 paired comparison.
mod asc;
pub(super) mod profile;
pub(super) mod source;

pub(crate) use asc::{render, status, DiffOptions};
use std::path::Path;
use std::process::ExitCode;

const HELP: &str = "Usage: xumi physical check TARGET.toml --toolchain TOOLS.toml
       xumi physical plan PACKAGE:TASK --extension DIR [--locked LOCK] [options]
       xumi physical crosscheck PACKAGE:TASK --extension DIR --locked LOCK --trust --out DIR [--check] [options]
       xumi physical restore TILES.toml ROUTED.json SOURCE.asc DECODED.asc -o NEW.json
       xumi diff OLD NEW --target TARGET.toml --toolchain TOOLS.toml --physical-out NEW_DIR [--json] [design options]
Task options: [--part PART] [--package PACKAGE] [--require ROLE]... [--param ID=VALUE]...
              [--tool ID=PROGRAM]... [--input ID=FILE]... [--timeout SECONDS]
              [--project MANIFEST [--config NAME] | --lib FILE | --image ID=FILE | -P NAME=VALUE]
External cross-checks only, not native device implementation.
Plan only reads inputs; inspect missing capabilities and command arguments before granting trust.
Crosscheck runs trusted native tools (not sandboxed). --check rebuilds without replacing the original.
Check explicit target inputs, or compare mapped cells and routed timing using
the same constraints, placement seeds, model and reference vectors. Only select
a toolchain and HDL model you trust. Timing estimates are not sign-off.
Restore compares ASC tiles and recovers LUT, register and RAM settings on
the supplied nextpnr wiring, not an independently decoded routing graph.";

pub(crate) fn run(mut args: impl Iterator<Item = String>) -> Result<ExitCode, String> {
    match args.next().as_deref() {
        Some("--help" | "-h") => {
            println!("{HELP}");
            Ok(ExitCode::SUCCESS)
        }
        Some(mode @ ("plan" | "crosscheck")) => crate::commands::extensions::physical(mode, args),
        Some("check") => {
            let target = args.next().ok_or(HELP)?;
            if args.next().as_deref() != Some("--toolchain") {
                return Err(HELP.into());
            }
            let tools = args.next().ok_or(HELP)?;
            if args.next().is_some() {
                return Err(HELP.into());
            }
            let report = asc::check(Path::new(&target), Path::new(&tools))?;
            crate::deliver(report, None, std::iter::empty())
        }
        Some("restore") => {
            let [layout, routed, original, decoded, flag, out]: [String; 6] =
                args.collect::<Vec<_>>().try_into().map_err(|_| HELP)?;
            if flag != "-o" || out == "-" {
                return Err(HELP.into());
            }
            let report = asc::restore(&layout, &routed, &original, &decoded, &out)?;
            println!("{report}");
            Ok(ExitCode::SUCCESS)
        }
        _ => Err(HELP.into()),
    }
}
