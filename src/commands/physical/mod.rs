//! Command dispatch. The ASC adapter owns the original v1 paired comparison.
mod asc;
pub(super) mod source;

pub(crate) use asc::{render, status, DiffOptions};
use std::path::Path;
use std::process::ExitCode;

const HELP: &str = "Usage: xumi physical check TARGET.toml --toolchain TOOLS.toml
       xumi physical restore TILES.toml ROUTED.json SOURCE.asc DECODED.asc -o NEW.json
       xumi diff OLD NEW --target TARGET.toml --toolchain TOOLS.toml --physical-out NEW_DIR [--json] [design options]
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
