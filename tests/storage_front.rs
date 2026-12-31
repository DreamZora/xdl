//! Check storage at the typed IR boundary, independently of execution or lowering.
use num_bigint::BigUint;
use std::collections::BTreeMap;
use xumi::ir::{Design, Edge, Op, ReadMode, Role, Type};
use xumi::project::Project;
use xumi::{compile, Span};

const RAM: &str = include_str!("../examples/storage/ram.xum");
const FIFO: &str = include_str!("../examples/storage/fifo.xum");

fn token(source: &str, span: Span) -> &str {
    &source.lines().nth(span.line - 1).unwrap()[span.column - 1..span.end_column - 1]
}

fn reference(d: &Design, id: usize, ty: Type, name: &str) {
    let node = &d.nodes[id];
    assert_eq!(node.ty, ty);
    assert!(matches!(&node.op, Op::Ref(signal) if signal == name));
}

#[test]
fn ports_and_address_widths_for_all_reference_shapes() {
    // Keep the independent non-power-of-two address widths visible.
    for (depth, bits) in [(1, 1), (2, 1), (3, 2), (5, 3), (8, 3), (9, 4), (16, 4)] {
        for width in [1, 8, 17] {
            let params = BTreeMap::from([
                ("W".into(), BigUint::from(width)),
                ("D".into(), BigUint::from(depth)),
            ]);
            let fifo = compile("fifo.xum", FIFO, &params).unwrap();
            let cells = &fifo.memories[0];
            assert_eq!((cells.width, cells.depth), (width, depth));
            assert_eq!(cells.read.mode, ReadMode::Now);
            assert!(cells.read.enable.is_none());
            let write = cells.write.as_ref().unwrap();
            assert!(write.mask.is_none());
            reference(&fifo, cells.read.address, Type::Uint(bits), "head");
            reference(&fifo, write.address, Type::Uint(bits), "tail");
            reference(&fifo, write.enable, Type::Bit, "push");

            if matches!(depth, 2 | 16) {
                continue;
            }
            for (mode, expr) in [
                (ReadMode::Old, "read_old(cells, raddr, re)"),
                (ReadMode::New, "read_new(cells, raddr, re)"),
                (ReadMode::Now, "read_now(cells, raddr)"),
            ] {
                let text = RAM.replace("read_old(cells, raddr, re)", expr);
                let d = compile("ram.xum", &text, &params).unwrap();
                assert_eq!(d.memories.len(), 1);
                let m = &d.memories[0];
                assert_eq!((m.width, m.depth, m.read.mode), (width, depth, mode));
                assert_eq!(token(&text, m.at), "cells");
                assert_eq!(token(&text, m.width_at), "W");
                assert_eq!(token(&text, m.depth_at), "D");
                assert_eq!(token(&text, m.read.at), expr.split_once('(').unwrap().0);
                assert_eq!(m.domain, "default");
                let clock = &d.domains[&m.domain];
                assert_eq!(clock.clock, "clk");
                assert_eq!(token(&text, clock.at), "rising");
                assert!(m.initial.is_none() && m.image.is_none() && m.init_at.is_none());
                let output = d.signals.iter().find(|s| s.name == m.read.name).unwrap();
                assert_eq!(output.name, "result");
                assert_eq!(output.ty, Type::Uint(width));
                assert_eq!(output.domain.as_deref(), Some(m.domain.as_str()));
                assert!(matches!(output.role, Role::Memory { index: 0 }));
                reference(&d, m.read.address, Type::Uint(bits), "raddr");
                if mode == ReadMode::Now {
                    assert!(m.read.enable.is_none());
                } else {
                    reference(&d, m.read.enable.unwrap(), Type::Bit, "re");
                }
                let w = m.write.as_ref().unwrap();
                assert_eq!(w.at.line, 11);
                assert_eq!(token(&text, w.at), "cells");
                reference(&d, w.address, Type::Uint(bits), "waddr");
                reference(&d, w.data, Type::Uint(width), "wdata");
                reference(&d, w.enable, Type::Bit, "we");
                reference(&d, w.mask.unwrap(), Type::Uint(width), "mask");
            }
        }
    }
}

#[test]
fn malformed_or_duplicate_ports_fail_before_lowering() {
    let write = "write cells(waddr, wdata, we, mask)";
    let read = "port result = read_old(cells, raddr, re)";
    for (before, after, code) in [
        ("depth D", "depth 0", "E_RAM"),
        ("rising", "both", "E_RAM"),
        ("cells: uint[W]", "cells: bit", "E_TYPE"),
        ("read_old", "read_maybe", "E_RAM"),
        ("cells, raddr", "cells, wdata", "E_TYPE"),
        ("raddr, re)", "raddr, wdata)", "E_TYPE"),
        ("cells(waddr", "cells(wdata", "E_TYPE"),
        ("waddr, wdata", "waddr, waddr", "E_TYPE"),
        ("wdata, we", "wdata, mask", "E_TYPE"),
        ("we, mask)", "we, we)", "E_TYPE"),
        ("we, mask)", "we, 256)", "E_RANGE"),
        (read, "let result = wdata", "E_RAM"),
        (write, "", "E_RAM"),
        (write, "port extra = read_now(cells, raddr)", "E_RAM"),
        ("drive q", "write cells(waddr, wdata, we) drive q", "E_RAM"),
        ("result =", "q =", "E_DUP"),
        ("port result", "let cells = re port result", "E_DUP"),
        ("port result", "let result = re port result", "E_DUP"),
    ] {
        let source = RAM.replace(before, after);
        let e = compile("ram.xum", &source, &BTreeMap::new()).unwrap_err();
        assert_eq!(e.code, code, "{before} -> {after}: {e:?}");
        assert!(!token(&source, e.at).is_empty(), "{e:?}");
    }
}

#[test]
fn falling_edge_reset_none_and_each_domain_has_its_own_ports() {
    let source = "module Split(in a:clock, in b:clock, in x:uint[1] @left, out q:uint[1] @right) {
        domain left = rising(a) reset none
        domain right = falling(b) reset none
        sync left {
            ram m: uint[1] depth 1
            port first = read_now(m, x)
            write m(0, 1, 1)
        }
        sync right {
            ram n: uint[1] depth 1
            port second = read_old(n, 0, 1)
            write n(0, 1, 1)
            drive q = second
        }
    }";
    let d = compile("split", source, &Default::default()).unwrap();
    assert_eq!(d.memories.len(), 2);
    let domain = &d.domains[&d.memories[1].domain];
    assert_eq!(domain.edge, Edge::Falling);
    assert!(domain.reset.is_none());
    for mode in ["async", "async_sync"] {
        let text = source
            .replace("in b:clock", "in b:clock, in rst:reset")
            .replace(
                "falling(b) reset none",
                &format!("falling(b) reset {mode} high(rst)"),
            );
        let error = compile("split", &text, &Default::default()).unwrap_err();
        assert_eq!(error.code, "E_RAM", "{mode}: {error:?}");
        assert_eq!(token(&text, error.at), "n");
    }
    for (old, new) in [
        ("n, 0, 1", "n, x, 1"),
        ("write n(0, 1", "write n(x, 1"),
        ("q = second", "q = first"),
        ("n, 0, 1", "m, 0, 1"),
        ("write n(", "write m("),
    ] {
        let text = source.replace(old, new);
        let error = compile("split", &text, &Default::default()).unwrap_err();
        assert_eq!(error.code, "E_CDC", "{new}: {error:?}");
    }
}

#[test]
fn constant_port_context_is_not_inherited_by_an_untyped_let() {
    // F15. The write data gives the pair of literals an eight-bit target.
    let direct = RAM.replace("waddr, wdata,", "waddr, re ? 128 : 127,");
    let d = compile("ram", &direct, &Default::default()).unwrap();
    let data = d.memories[0].write.as_ref().unwrap().data;
    assert_eq!(d.nodes[data].ty, Type::Uint(8));
    let bounds = direct.replace("128 : 127", "0 : 255");
    compile("ram", &bounds, &Default::default()).unwrap();
    let overflow = bounds.replace("255", "256");
    let error = compile("ram", &overflow, &Default::default()).unwrap_err();
    assert_eq!(error.code, "E_RANGE");
    assert_eq!(token(&overflow, error.at), "256");
    let local = direct.replace(
        "write cells(waddr, re ? 128 : 127,",
        "let choice = re ? 128 : 127 write cells(waddr, choice,",
    );
    let error = compile("ram", &local, &Default::default()).unwrap_err();
    assert_eq!(error.code, "E_TYPE");
    assert_eq!(token(&local, error.at), "?");
}

#[test]
fn contextual_rom_and_init_do_not_change_existing_identifiers() {
    let text = "module M(in rom:bit, out q:bit) { let init = rom drive q = init }";
    compile("m", text, &Default::default()).unwrap();
}

#[test]
fn channel_keywords_still_reject_names_in_existing_designs() {
    // F17. Replay each original naming conflict and check the diagnostic span.
    for (file, text, name, keyword, line) in [
        // Keep the launch binding testable even without arrays and word shifts.
        (
            "Launch.xum",
            "module Launch(in clk: clock, in rst: bit, in idle: bit, in valid_in: bit, out q: bit) {
    sync rising(clk) reset high(rst) {
        let launch = idle & valid_in
        drive q = launch
    }
}",
            "launch",
            "accept",
            3,
        ),
        #[cfg(all(
            feature = "named-data",
            feature = "static-generate",
            feature = "word-ops"
        ))]
        (
            "Cordic.xum",
            include_str!("../examples/dsp/Cordic.xum"),
            "launch",
            "accept",
            17,
        ),
        (
            "Rle.xum",
            include_str!("../examples/rle/Rle.xum"),
            "pop",
            "send",
            19,
        ),
    ] {
        let mut project = Project::default();
        let mut sources = BTreeMap::from([(file.into(), text.into())]);
        if file == "Cordic.xum" {
            sources.insert(
                "CordicShift.xum".into(),
                include_str!("../examples/dsp/CordicShift.xum").into(),
            );
        }
        project.build(&sources, file, &Default::default()).unwrap();
        let bad = text.replace(name, keyword);
        sources.insert(file.into(), bad.clone());
        let e = project
            .build(&sources, file, &Default::default())
            .unwrap_err();
        assert_eq!(e.code, "E_NAME");
        assert_eq!(e.source.as_deref(), Some(file));
        assert_eq!((e.at.line, e.at.column), (line, 13));
        assert_eq!(token(&bad, e.at), keyword);
        assert!(e.message.contains(keyword));
    }
}
