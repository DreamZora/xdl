//! Native subcommands share the executable and never search for a script or plugin.
use std::process::ExitCode;
type Handler = fn(std::iter::Skip<std::env::Args>) -> Result<ExitCode, String>;

pub(crate) use crate::session::v1::digest;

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
    assist => "Compare complete checked replays with unsaved source changes",
    enums => "Generate a checked decoder and trace its branches to an encoding table.",
    project => "Build and test an xdl.toml workspace; inspect or lock its dependencies.",
    regmap => "Generate an XDL register bank, software bindings, address table and test vectors",
    trace => "Trace bit dependencies through hierarchy and adjacent samples",
    wiring => "Check endpoint intent and generate field layouts",
}
