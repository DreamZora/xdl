use std::borrow::Cow;
use std::path::Path;

// Escape the union of Verilog and SystemVerilog keywords in both dialects.
// The trailing space ends an escaped identifier even before punctuation.
pub(super) fn ident(name: &str) -> Cow<'_, str> {
    // Xumi does not allow '$' in source identifiers. Instance outputs therefore
    // get a distinct local net without emitting a hierarchical reference.
    if let Some((instance, port)) = name.split_once('.') {
        Cow::Owned(format!("{instance}${port}"))
    } else if KEYWORDS.binary_search(&name).is_ok() {
        Cow::Owned(format!("\\{name} "))
    } else {
        Cow::Borrowed(name)
    }
}

pub(crate) fn source_path(source: &str) -> String {
    let path = Path::new(source);
    let cwd = std::env::current_dir().ok();
    let local = cwd
        .as_ref()
        .and_then(|dir| path.strip_prefix(dir).ok())
        .unwrap_or(path);
    let mut text = String::new();
    for c in local.to_string_lossy().chars() {
        match c {
            '\n' => text.push_str("\\n"),
            '\r' => text.push_str("\\r"),
            '\t' => text.push_str("\\t"),
            c if c.is_control() || matches!(c, '\u{2028}' | '\u{2029}') => {
                text.extend(c.escape_unicode())
            }
            c => text.push(c),
        }
    }
    text
}

// Keep sorted for binary search.
#[rustfmt::skip]
const KEYWORDS: &[&str] = &[
    "accept_on", "alias", "always", "always_comb", "always_ff", "always_latch", "and", "assert",
    "assign", "assume", "automatic", "before", "begin", "bind", "bins", "binsof", "bit",
    "break", "buf", "bufif0", "bufif1", "byte", "case", "casex", "casez", "cell", "chandle",
    "checker", "class", "clocking", "cmos", "config", "const", "constraint", "context",
    "continue", "cover", "covergroup", "coverpoint", "cross", "deassign", "default", "defparam",
    "design", "disable", "dist", "do", "edge", "else", "end", "endcase", "endchecker",
    "endclass", "endclocking", "endconfig", "endfunction", "endgenerate", "endgroup",
    "endinterface", "endmodule", "endpackage", "endprimitive", "endprogram", "endproperty",
    "endsequence", "endspecify", "endtable", "endtask", "enum", "event", "eventually", "expect",
    "export", "extends", "extern", "final", "first_match", "for", "force", "foreach", "forever",
    "fork", "forkjoin", "function", "generate", "genvar", "global", "highz0", "highz1", "if",
    "iff", "ifnone", "ignore_bins", "illegal_bins", "implements", "implies", "import", "incdir",
    "include", "initial", "inout", "input", "inside", "instance", "int", "integer",
    "interconnect", "interface", "intersect", "join", "join_any", "join_none", "large", "let",
    "liblist", "library", "local", "localparam", "logic", "longint", "macromodule", "matches",
    "medium", "modport", "module", "nand", "negedge", "nettype", "new", "nexttime", "nmos",
    "nor", "noshowcancelled", "not", "notif0", "notif1", "null", "or", "output", "package",
    "packed", "parameter", "pmos", "posedge", "primitive", "priority", "program", "property",
    "protected", "pull0", "pull1", "pulldown", "pullup", "pulsestyle_ondetect",
    "pulsestyle_onevent", "pure", "rand", "randc", "randcase", "randsequence", "rcmos", "real",
    "realtime", "ref", "reg", "reject_on", "release", "repeat", "restrict", "return", "rnmos",
    "rpmos", "rtran", "rtranif0", "rtranif1", "s_always", "s_eventually", "s_nexttime",
    "s_until", "s_until_with", "scalared", "sequence", "shortint", "shortreal", "showcancelled",
    "signed", "small", "soft", "solve", "specify", "specparam", "static", "string", "strong", "strong0",
    "strong1", "struct", "super", "supply0", "supply1", "sync_accept_on", "sync_reject_on",
    "table", "tagged", "task", "this", "throughout", "time", "timeprecision", "timeunit",
    "tran", "tranif0", "tranif1", "tri", "tri0", "tri1", "triand", "trior", "trireg", "type",
    "typedef", "union", "unique", "unique0", "unsigned", "until", "until_with", "untyped",
    "use", "uwire", "var", "vectored", "virtual", "void", "wait", "wait_order", "wand", "weak",
    "weak0", "weak1", "while", "wildcard", "wire", "with", "within", "wor", "xnor", "xor",
];

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn escaped_names_end_with_whitespace() {
        assert!(KEYWORDS.windows(2).all(|pair| pair[0] < pair[1]));
        assert_eq!(ident("always"), "\\always ");
        assert_eq!(ident("always_ff"), "\\always_ff ");
        assert_eq!(ident("soft"), "\\soft ");
        assert_eq!(ident("Always"), "Always");
        assert_eq!(ident("wire$add"), "wire$add");
        assert_eq!(ident("wire.output"), "wire$output");
    }

    #[test]
    fn source_path_stays_on_one_line() {
        assert_eq!(
            source_path("folder/line\nendmodule\r.xum"),
            "folder/line\\nendmodule\\r.xum"
        );
    }
}
