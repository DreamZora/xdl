pub mod fabric;
pub mod ir;
mod parameters;
pub use parameters::{Parameter, Parameters};
pub mod project;
pub mod sim;
pub mod syntax;
pub mod timing;
pub mod verification;
#[derive(Debug, Clone, Copy, PartialEq, Eq, serde::Serialize)]
pub struct Span {
    pub line: usize,
    pub column: usize,
    pub end_column: usize,
}
/// Optional provenance for diagnostics emitted by project, timing and replay APIs.
#[derive(Debug, Clone, Default)]
pub struct ErrorContext {
    pub secondary: Option<(String, Span)>,
    pub instance: Option<String>,
    pub parameters: Option<Parameters>,
    pub event: Option<serde_json::Value>,
}

#[derive(Debug, Clone)]
pub struct Error {
    /// A separate constraint file can be the primary diagnostic location.
    pub source: Option<String>,
    pub at: Span,
    pub code: &'static str,
    pub message: String,
    pub context: Option<Box<ErrorContext>>,
}
impl Error {
    pub fn new(at: Span, code: &'static str, message: impl Into<String>) -> Self {
        Self {
            source: None,
            at,
            code,
            message: message.into(),
            context: None,
        }
    }

    pub fn context_mut(&mut self) -> &mut ErrorContext {
        self.context.get_or_insert_with(Default::default)
    }

    // Keep the most specific location and specialization as an error bubbles
    // through outer instances. Allocate provenance only on the failure path.
    pub(crate) fn related(mut self, file: &str, at: Span) -> Self {
        self.context_mut()
            .secondary
            .get_or_insert_with(|| (file.to_owned(), at));
        self
    }

    pub(crate) fn in_instance(mut self, path: &str, params: &Parameters) -> Self {
        let ctx = self.context_mut();
        ctx.instance.get_or_insert_with(|| path.to_owned());
        ctx.parameters.get_or_insert_with(|| params.clone());
        self
    }
}
pub type Result<T> = std::result::Result<T, Error>;

mod dump;
mod elab;
mod notices;
pub use notices::ParameterNotice;
pub mod rtl;
mod rtlil;
mod verify_map;
#[cfg(feature = "named-data")]
pub use dump::data_layout;
pub use dump::dump;
use num_bigint::BigUint;
use std::collections::BTreeMap;
pub use verify_map::{strict_json, SavedMap};

/// Parse and type-check one Xumi module. The path is used only for source mapping.
pub fn compile(source: &str, text: &str, params: &BTreeMap<String, BigUint>) -> Result<ir::Design> {
    Ok(compile_with_timing(source, text, params, &[])?.design)
}

/// Constraints are checked separately and never modify the hardware graph.
#[derive(Debug)]
pub struct Compilation {
    pub design: ir::Design,
    pub timing: timing::TimingIr,
    pub notices: Vec<ParameterNotice>,
}

/// Files are explicitly selected (path, contents) pairs. No directory scan or I/O.
pub fn compile_with_timing(
    source: &str,
    text: &str,
    params: &BTreeMap<String, BigUint>,
    files: &[(&str, &str)],
) -> Result<Compilation> {
    compile_configured(source, text, &parameters::numeric(params), files)
}

/// Check one module with explicit natural and boolean configuration values.
pub fn compile_configured(
    source: &str,
    text: &str,
    params: &Parameters,
    files: &[(&str, &str)],
) -> Result<Compilation> {
    let module = syntax::parse_standalone(text)?;
    let (design, constants, unverified) = elab::build(source, &module, params)?;
    let timing = timing::check(&design, &module, &constants, files)
        .map_err(|error| error.in_instance(&design.module, &design.parameter_values()))?;
    let notices = if unverified {
        vec![ParameterNotice::new(&design, &module, &design.module)]
    } else {
        Vec::new()
    };
    Ok(Compilation {
        design,
        timing,
        notices,
    })
}
