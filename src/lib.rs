pub mod ir;
pub mod sim;
pub mod syntax;
pub mod timing;
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Span {
    pub line: usize,
    pub column: usize,
    pub end_column: usize,
}
#[derive(Debug)]
pub struct Error {
    pub at: Span,
    pub code: &'static str,
    pub message: String,
}
impl Error {
    pub fn new(at: Span, code: &'static str, message: impl Into<String>) -> Self {
        Self {
            at,
            code,
            message: message.into(),
        }
    }
}
pub type Result<T> = std::result::Result<T, Error>;

mod dump;
mod elab;
pub mod rtl;
pub use dump::dump;
use num_bigint::BigUint;
use std::collections::BTreeMap;

/// Parse and type-check one XDL module. The path is used only for source mapping.
pub fn compile(source: &str, text: &str, params: &BTreeMap<String, BigUint>) -> Result<ir::Design> {
    let module = syntax::parse(text)?;
    // Never allow a parsed clock requirement to disappear during lowering.
    if let Some(first) = module.timing.first() {
        let at = match first {
            syntax::Timing::Clock { at, .. } | syntax::Timing::Require { at, .. } => *at,
        };
        return Err(Error::new(
            at,
            "E_TIMING_UNSUPPORTED",
            "timing binding required",
        ));
    }
    elab::build(source, &module, params)
}
