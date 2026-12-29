//! Explicit crossing checks share the mapper and OpenSTA reader with full timing.
use std::process::ExitCode;

pub(crate) fn run(args: impl Iterator<Item = String>) -> Result<ExitCode, String> {
    super::timing::dispatch(args, true)
}
