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
    enums => "Generate or verify a decoder and its line map from an encoding table",
    records => "Export fields, generate codecs and verify named instance connections",
    wiring => "Check endpoint intent and generate field layouts",
}
