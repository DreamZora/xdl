//! Parameterized exports need the original (pre-unrolling) source snapshot.
use std::collections::BTreeSet;
use xumi::project::Build;

#[cfg(all(feature = "named-data", feature = "static-generate"))]
pub(super) fn generate(
    build: &Build,
    required: &BTreeSet<String>,
) -> Result<xumi::rtl::parametric::Package, String> {
    xumi::rtl::parametric::package(build, required).map_err(|err| {
        format!(
            "{}:{}:{}: {}: {}",
            err.source.as_ref().unwrap_or(&build.root().design.source),
            err.at.line,
            err.at.column,
            err.code,
            err.message
        )
    })
}
