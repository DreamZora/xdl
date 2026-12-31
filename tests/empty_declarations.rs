//! Empty declaration lists cannot suppress diagnostics for remaining users.
use std::collections::BTreeMap;

#[test]
fn removing_the_last_declaration_still_reports_the_first_use_site() {
    let ram = include_str!("../examples/storage/ram.xum").replace("ram cells: uint[W] depth D", "");
    let write_only = ram.replace("port result = read_old(cells, raddr, re)", "");
    let event = include_str!("../examples/storage/event.xum")
        .replace("channel link: event_bridge from src to dst", "");
    let missing = "module Top(out q:bit){inst i=Leaf() drive q=i.q}";
    for (text, code, name) in [
        (ram.as_str(), "E_RAM", "cells"),
        (write_only.as_str(), "E_RAM", "cells"),
        (event.as_str(), "E_CHANNEL", "link"),
        (missing, "E_MODULE", "Leaf"),
    ] {
        let err = xumi::compile("top", text, &BTreeMap::new()).unwrap_err();
        assert_eq!(err.code, code, "{err:?}");
        let at = err.at;
        let line = text.lines().nth(at.line - 1).unwrap();
        assert_eq!(&line[at.column - 1..at.end_column - 1], name, "{err:?}");
    }
}
