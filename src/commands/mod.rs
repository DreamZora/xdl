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
    timing => "Export constraints and check mapped endpoint coverage with OpenSTA",
    clockpaths => "Check synchronizer chains against explicit clock relations",
    coverage => "Audit mapped models, routed connectivity and timing coverage",
}
