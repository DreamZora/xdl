//! Native subcommands share the executable and never search for a script or plugin.
use std::process::ExitCode;
type Handler = fn(std::iter::Skip<std::env::Args>) -> Result<ExitCode, String>;

pub(crate) use crate::session::v1::digest;

pub(crate) mod assist;
mod bench;
mod bind;
mod clock_model;
mod clockpaths;
mod compat;
mod contracts;
mod coverage;
mod device;
mod editor;
mod enums;
mod expand;
mod explain;
mod export;
mod extensions;
mod implement;
mod mapping;
mod memory;
mod mutants;
pub(crate) mod physical;
mod placement;
mod process;
pub(crate) mod project;
mod properties;
mod ranges;
mod records;
mod regmap;
mod replay;
pub(crate) mod resources;
mod rtl_ip;
mod timing;
mod topology;
mod trace;
mod vendor;
pub(crate) mod verify;
mod wave;
mod wiring;

pub(super) fn lookup(name: &str) -> Option<Handler> {
    match name {
        "catalog" => Some(crate::catalog::run),
        "diff" => Some(crate::diff::run),
        _ => TOOLS.iter().find(|t| t.0 == name).map(|t| t.2),
    }
}

// Leave module declarations visible to rustfmt and IDEs; keep help and
// dispatch in a single registry to prevent names drifting from handlers.
macro_rules! tools {
    ($($name:ident => $description:literal,)*) => {
        pub(super) const TOOLS: &[(&str, &str, Handler)] = &[
            $((stringify!($name), $description, $name::run),)*
        ];
    }
}

tools! {
    assist => "Trace failures and review drafts against selected tests, wiring and hardware budgets",
    bench => "Run seeded feedback stimuli, score transactions and reduce failures",
    bind => "Deliver logical and physical RTL with optional model verification",
    clock_model => "Check a multiplied clock against its digital and OpenSTA models",
    clockpaths => "Check synchronizer chains against explicit clock relations",
    compat => "Negotiate interface versions, inspect tasks or migrate a locked project",
    contracts => "Check and replay stream contracts, transfers, stalls and cancellation",
    coverage => "Audit mapped models, routed connectivity and timing coverage",
    device => "Check or compile device data and compare native implementation results",
    editor => "Format files, preview checked edits or serve LSP with xumi editor fmt|edit|lsp",
    enums => "Generate or verify a decoder and its line map from an encoding table",
    expand => "Expand a bounded Xumi template and check its source map",
    explain => "Show a checked, runnable circuit for a syntax topic or diagnostic code",
    export => "Package portable Verilog or SystemVerilog, source maps and passive assertions",
    extensions => "Inspect or lock package roots and run a trusted declarative task",
    implement => "Synthesize, place, route and encode an image using only explicit device data",
    mapping => "Map direct gates or required word operations to an explicit target",
    memory => "Inspect banks and generate, compare or lock storage implementations",
    mutants => "Find which tests, wiring rules and budgets expose or miss a hardware mutation",
    physical => "Plan, cross-check or compare external device results",
    placement => "Place and audit a registered arithmetic block against an explicit target",
    process => "Run or replay an explicitly authorized tool in a fresh directory",
    project => "Build and test workspaces or configuration matrices and inspect project locks",
    properties => "Check sampled properties, observe internal signals and replay SAT witnesses",
    ranges => "Check input ranges and report overflow witnesses",
    records => "Export fields, generate codecs and verify named instance connections",
    regmap => "Generate a Xumi register bank, software bindings, address table and test vectors",
    replay => "Check a mapped netlist, pin links and independent event or write observations",
    resources => "Inventory hardware, compare reports and check optional Yosys budgets",
    rtl_ip => "Inspect external RTL, bind one Xumi instance and replay both hardware views",
    timing => "Export constraints and check mapped endpoint coverage with OpenSTA",
    topology => "Locate generated lines or build a Xumi layout from a table",
    trace => "Trace bit dependencies through hierarchy and adjacent samples",
    vendor => "Install locked Xumi sources offline or explicitly fetch Git commits",
    verify => "Check equivalence and finite event calendars or score deterministic trials",
    wave => "Capture selected native signals as VCD or resolve a verified external location",
    wiring => "Check endpoint intent and stream contracts; plan and emit adapters or layouts",
}
