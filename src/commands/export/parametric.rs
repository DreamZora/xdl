//! Parameterized exports need the original (pre-unrolling) source snapshot.
use serde_json::Value;
use xumi::project::Build;

#[cfg(all(feature = "named-data", feature = "static-generate"))]
pub(super) fn generate(build: &Build) -> Result<(String, Value, Value), String> {
    xumi::rtl::parametric::emit(build).map_err(|err| {
        format!(
            "{}:{}:{}: {}: {}",
            build.root().design.source,
            err.at.line,
            err.at.column,
            err.code,
            err.message
        )
    })
}

#[cfg(not(all(feature = "named-data", feature = "static-generate")))]
pub(super) fn generate(_: &Build) -> Result<(String, Value, Value), String> {
    Err("E_PARAMETRIC: this build lacks named-data and static-generate support".into())
}
