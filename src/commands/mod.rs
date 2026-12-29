//! Native subcommands share the executable and never search for a script or plugin.
use std::process::ExitCode;
type Handler = fn(std::iter::Skip<std::env::Args>) -> Result<ExitCode, String>;

macro_rules! commands {
    ($($name:ident => $description:literal,)*) => {
        $(pub(crate) mod $name;)*

        pub(super) fn lookup(command: &str) -> Option<Handler> {
            match command {
                "catalog" => Some(crate::catalog::run),
                "diff" => Some(crate::diff::run),
                $(stringify!($name) => Some($name::run),)*
                _ => None,
            }
        }

        pub(super) const TOOLS: &[(&str, &str)] = &[
            $( (stringify!($name), $description), )*
        ];
    };
}

commands! {
    contracts => "Check and replay stream contracts, transfers, stalls and cancellation.",
    properties => "Check sampled properties, observe internal signals and replay SAT witnesses.",
    trace => "Trace bit dependencies through hierarchy and adjacent samples",
    verify => "Compare hardware with a reference; generate and score deterministic trials.",
}
