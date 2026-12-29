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
    bind => "deliver logical and physical RTL with optional model verification",
    clock_model => "Prepare and verify a digital multiplied clock and its OpenSTA pin view.",
    clockpaths => "Check synchronizer chains against explicit clock relations",
    contracts => "Check and replay stream contracts, transfers, stalls and cancellation.",
    coverage => "Audit mapped models, routed connectivity and timing coverage",
    editor => "fmt [FILE|-] [--check|--write] | lsp [--project xdl.toml]",
    enums => "Generate a checked decoder and trace its branches to an encoding table.",
    enums => "Generate or verify a decoder and its line map from an encoding table",
    expand => "Expand a bounded XDL template and check its source map",
    extensions => "inspect or lock package roots and run a trusted declarative task",
    mapping => "Map direct gates or required word operations to an explicit target.",
    memory => "Report logical storage, port clocks, masks and shared write buses",
    physical => "Check physical comparison inputs for xdl diff --target.",
    process => "run or replay an explicitly authorized tool in a fresh directory",
    project => "Build and test an xdl.toml workspace; inspect or lock its dependencies.",
    properties => "Check sampled properties, observe internal signals and replay SAT witnesses.",
    ranges => "check finite input domains and witness overflows on checked IR",
    records => "Export fields, generate codecs and verify named instance connections",
    regmap => "Generate an XDL register bank, software bindings, address table and test vectors",
    replay => "Check a mapped netlist, pin links and independent event or write observations.",
    resources => "Inventory hardware, compare reports and check optional Yosys budgets",
    rtl_ip => "Inspect external RTL, bind one XDL instance and replay both hardware views",
    timing => "Export constraints and check mapped endpoint coverage with OpenSTA",
    topology => "Locate generated lines or build an XDL layout from a table",
    trace => "Trace bit dependencies through hierarchy and adjacent samples",
    vendor => "Install locked XDL sources offline or explicitly fetch Git commits",
    verify => "Compare hardware with a reference; generate and score deterministic trials.",
    wiring => "Check endpoint intent and generate field layouts",
}
