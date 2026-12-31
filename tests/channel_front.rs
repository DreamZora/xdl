//! Check the protocol boundary, independently of RTL output and event scheduling.
use num_bigint::BigUint;
use std::collections::BTreeMap;
use xumi::compile;
use xumi::ir::{Design, Op, ReadMode, Role, Signal, Type};

const EVENT: &str = include_str!("../examples/storage/event.xum");
const FIFO: &str = include_str!("../examples/storage/async_fifo.xum");

fn signal<'a>(d: &'a Design, name: &str, owner: &str, ty: Type) -> &'a Signal {
    let s = d.signals.iter().find(|s| s.name == name).unwrap();
    assert_eq!(s.domain.as_deref(), Some(owner), "{name}");
    assert_eq!(s.ty, ty, "{name}");
    s
}

#[test]
fn reject_unsafe_bindings_at_the_source() {
    let send = "send link(valid_in)";
    let accept = "accept link(ready_out)";
    for (old, new, code, token) in [
        ("to dst", "to src", "E_CHANNEL", "src"),
        ("to dst", "to missing", "E_CHANNEL", "missing"),
        ("falling(clk_dst)", "falling(clk_src)", "E_CHANNEL", "dst"),
        (
            "falling(clk_dst) reset async_sync low(rst_n)",
            "falling(clk_dst) reset none",
            "E_CHANNEL",
            "link",
        ),
        (
            "falling(clk_dst) reset async_sync low(rst_n)",
            "falling(clk_dst) reset async_sync high(rst_n)",
            "E_RESET",
            "rst_n",
        ),
        (send, "", "E_CHANNEL", "link"),
        (accept, "", "E_CHANNEL", "link"),
        (send, "send link(1) send link(1)", "E_DUP", "link"),
        (accept, "accept link(1) accept link(1)", "E_DUP", "link"),
        (send, "send missing(valid_in)", "E_CHANNEL", "missing"),
        (send, accept, "E_CDC", "link"),
        (accept, send, "E_CDC", "link"),
        (accept, "accept link(valid_in)", "E_CDC", "valid_in"),
        (send, "send link(ready_out)", "E_CDC", "ready_out"),
        (send, "send link(1, 1)", "E_SYNTAX", "1"),
        ("link.ready", "link.valid", "E_CDC", "valid"),
        ("link.valid", "link.data", "E_NAME", "data"),
        ("link.ready", "link.req", "E_NAME", "req"),
        ("channel link", "channel src", "E_DUP", "src"),
    ] {
        let src = EVENT.replace(old, new);
        let err = compile("event.xum", &src, &BTreeMap::new()).unwrap_err();
        assert_eq!(err.code, code, "{new}: {err:?}");
        let at = err.at;
        assert_eq!(
            &src.lines().nth(at.line - 1).unwrap()[at.column - 1..at.end_column - 1],
            token,
            "{err:?}"
        );
        if code == "E_DUP" {
            assert!(err.context.as_ref().unwrap().secondary.is_some());
        }
    }
    let separate = EVENT
        .replace("in rst_n: reset", "in rst_n: reset, in other: reset")
        .replacen("low(rst_n)", "low(other)", 1);
    assert_eq!(
        compile("event.xum", &separate, &BTreeMap::new())
            .unwrap_err()
            .code,
        "E_CHANNEL"
    );
}

#[test]
fn fifo_arity_shape_and_payload_are_checked_before_lowering() {
    let send = "send link(valid_in, data_in)";
    for (old, new, code) in [
        ("async_fifo[W, D]", "async_fifo[0, D]", "E_CHANNEL"),
        ("async_fifo[W, D]", "async_fifo[W, 0]", "E_CHANNEL"),
        ("async_fifo[W, D]", "async_fifo[W, 1]", "E_CHANNEL"),
        ("async_fifo[W, D]", "async_fifo[W, 3]", "E_CHANNEL"),
        (
            "async_fifo[W, D]",
            "async_fifo[W, 9223372036854775808]",
            "E_CHANNEL",
        ),
        (send, "send link(valid_in)", "E_SYNTAX"),
        (send, "send link(data_in, data_in)", "E_TYPE"),
        (send, "send link(valid_in, valid_in)", "E_TYPE"),
        (send, "send link(valid_in, 256)", "E_RANGE"),
        (send, "send link(valid_in, link.data)", "E_CDC"),
        ("link.data", "link.head", "E_NAME"),
        ("link.data", "link.valid", "E_TYPE"),
        ("link.data", "data_in", "E_CDC"),
    ] {
        let err = compile("fifo.xum", &FIFO.replace(old, new), &BTreeMap::new()).unwrap_err();
        assert_eq!(err.code, code, "{new}: {err:?}");
    }
}

#[test]
fn bridge_crosses_only_registered_toggles_and_local_release() {
    let both = EVENT
        .replace(
            "sync src {",
            "channel echo: event_bridge from dst to src
        sync src { accept echo(link.ready)",
        )
        .replace("sync dst {", "sync dst { send echo(link.valid)")
        .replace("low(rst_n)", "high(rst_n)");
    let d = compile("both.xum", &both, &BTreeMap::new()).unwrap();
    assert!(d.memories.is_empty());
    for (name, src, dst) in [("link", "src", "dst"), ("echo", "dst", "src")] {
        for (field, local, remote, owner) in [
            ("req", "req_sync", src, dst),
            ("ack", "ack_sync", dst, src),
            ("writer_up", "writer_seen", src, dst),
            ("reader_up", "reader_seen", dst, src),
        ] {
            let input = format!("{name}${field}");
            let source = signal(&d, &input, remote, Type::Bit);
            if field.ends_with("_up") {
                assert!(matches!(source.role, Role::Released));
            } else {
                assert!(
                    matches!(source.role, Role::Reg { reset: Some(_), next } if next < d.nodes.len())
                );
            }
            let sync = signal(&d, &format!("{name}${local}"), owner, Type::Bit);
            assert!(matches!(&sync.role, Role::SyncLevel { source, .. } if *source == input));
        }
        for (field, owner) in [("ready", src), ("valid", dst)] {
            let field = signal(&d, &format!("{name}${field}"), owner, Type::Bit);
            assert!(matches!(field.role, Role::Let { .. }));
        }
    }
}

#[test]
fn reverse_block_order_preserves_gray_crossing_and_gated_head() {
    let (header, rest) = FIFO.split_once("    sync src {").unwrap();
    let (sender, receiver) = rest.split_once("    sync dst {").unwrap();
    let reverse = format!(
        "{header}    sync dst {{{}    sync src {{{sender}}}",
        receiver.trim_end().strip_suffix('}').unwrap()
    );
    for source in [FIFO, &reverse] {
        for (width, depth, bits) in [(1usize, 2usize, 2), (17, 4, 3), (8, 512, 10)] {
            let params = BTreeMap::from([
                ("W".into(), BigUint::from(width)),
                ("D".into(), BigUint::from(depth)),
            ]);
            let d = compile("fifo.xum", source, &params).unwrap();
            let m = &d.memories[0];
            assert_eq!(
                (&*m.name, &*m.domain, m.width, m.depth),
                ("link$slots", "src", width, depth)
            );
            assert_eq!(m.read.mode, ReadMode::Now);
            let w = m.write.as_ref().unwrap();
            assert!(matches!(&d.nodes[w.data].op, Op::Ref(pin) if pin == "data_in"));
            assert!(source
                .lines()
                .nth(w.at.line - 1)
                .unwrap()
                .contains("send link"));
            assert!(source
                .lines()
                .nth(m.read.at.line - 1)
                .unwrap()
                .contains("accept link"));
            assert!(matches!(
                signal(&d, &m.read.name, "dst", Type::Uint(width)).role,
                Role::Memory { index: 0 }
            ));
            for (prefix, domain, peer, address) in [
                ("w", "src", "dst", w.address),
                ("r", "dst", "src", m.read.address),
            ] {
                assert_eq!(d.nodes[address].ty, Type::Uint(bits - 1));
                let name = format!("link${prefix}gray");
                assert!(matches!(
                    signal(&d, &name, domain, Type::Uint(bits)).role,
                    Role::Reg { .. }
                ));
                let remote = signal(&d, &format!("{name}_sync"), peer, Type::Uint(bits));
                assert!(matches!(&remote.role, Role::SyncLevel { source, .. } if source == &name));
            }
            let Role::Let { bind } = signal(&d, "link$data", "dst", Type::Uint(width)).role else {
                panic!()
            };
            let Op::Mux(valid, head, zero) = d.nodes[bind].op else {
                panic!()
            };
            assert!(matches!(&d.nodes[valid].op, Op::Ref(name) if name == "link$valid"));
            assert!(matches!(&d.nodes[head].op, Op::Ref(name) if name == &m.read.name));
            assert!(matches!(&d.nodes[zero].op, Op::Const(n) if n == &BigUint::from(0u8)));
        }
    }
}

#[test]
fn two_fifos_and_a_local_ram_keep_independent_storage_ids() {
    let source = FIFO
        .replace("in clk_src", "in aux: clock, in clk_src")
        .replace(
            "channel link",
            "domain local = rising(aux) reset none\n    channel link",
        )
        .replace(
            "sync src {",
            "channel other: async_fifo[W, 2] from dst to src
    sync src {
        accept other(link.ready)",
        )
        .replace(
            "sync dst {",
            "sync local {
        ram cells: uint[W] depth D
        port word = read_now(cells, 0)
        write cells(1, word, 0)
    }
    sync dst {
        let chosen = link.data
        send other(link.valid, chosen)",
        );
    let design = compile("multi.xum", &source, &BTreeMap::new()).unwrap();
    assert_eq!(design.memories.len(), 3);
    for (index, name, reader) in [
        (0, "cells", "local"),
        (1, "link$slots", "dst"),
        (2, "other$slots", "src"),
    ] {
        let m = &design.memories[index];
        assert_eq!(m.name, name);
        let result = signal(&design, &m.read.name, reader, Type::Uint(m.width));
        assert!(matches!(result.role, Role::Memory {index: i} if i == index));
    }
}
