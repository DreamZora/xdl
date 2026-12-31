//! Both SAT wrappers and passive port monitors expose the same three
//! before-edge indications. Escaped identifiers work in both RTL dialects.
use std::fmt::Write;

pub(in crate::commands) fn id(name: &str) -> String {
    format!("\\{name} ")
}

pub(in crate::commands) const OUTPUTS: [&str; 3] = ["xumi_hit", "xumi_checked", "xumi_failed"];

pub(in crate::commands) fn header<'a>(
    module: &str,
    inputs: impl Iterator<Item = (&'a String, &'a usize)>,
) -> String {
    let ports = inputs
        .map(|(name, width)| format!("input [{}:0] {}", width - 1, id(name)))
        .chain(OUTPUTS.map(|pin| format!("output {pin}")))
        .collect::<Vec<_>>();
    format!("module {module}({});\n", ports.join(", "))
}

pub(in crate::commands) fn gate(text: &mut String, live: &str, trigger: &str) {
    writeln!(
        text,
        "wire xumi_live = {live};\nassign xumi_hit = xumi_live && {trigger};"
    )
    .unwrap();
}

pub(in crate::commands) fn assertion(text: &mut String, violation: &str) {
    writeln!(
        text,
        "assign xumi_checked = xumi_hit;\nassign xumi_failed = xumi_hit && ({violation});"
    )
    .unwrap();
}
