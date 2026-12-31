use xumi::{
    compile,
    ir::Design,
    sim::{EventInterpreter, Interpreter, Observed, Values},
};

fn design(text: &str) -> Design {
    compile("events.xum", text, &Default::default()).unwrap()
}

fn pins(names: &str, bits: &str) -> Values {
    assert_eq!(names.split_whitespace().count(), bits.len());
    names
        .split_whitespace()
        .zip(bits.chars())
        .map(|(name, c)| (name.to_string(), c.to_digit(10).unwrap().into()))
        .collect()
}

fn outputs(names: &str, bits: &str) -> Observed {
    assert_eq!(names.split_whitespace().count(), bits.len());
    names
        .split_whitespace()
        .zip(bits.chars())
        .map(|(name, c)| (name.to_string(), c.to_digit(10).map(Into::into)))
        .collect()
}

#[test]
fn first_event_is_a_baseline_and_failed_input_does_not_consume_an_edge() {
    let d = design(include_str!("../examples/clocks/phases.xum"));
    let mut sim = EventInterpreter::new(&d).unwrap();
    let event = |s| pins("clk a b", s);
    assert_eq!(sim.event(&event("101")).unwrap(), outputs("a_q b_q", "xx"));
    assert_eq!(sim.event(&event("021")).unwrap_err().code, "E_VECTOR");
    assert_eq!(sim.event(&event("001")).unwrap(), outputs("a_q b_q", "x1"));
    assert_eq!(sim.event(&event("010")).unwrap(), outputs("a_q b_q", "x1"));
    assert_eq!(sim.event(&event("110")).unwrap(), outputs("a_q b_q", "11"));
}

#[test]
fn one_external_reset_releases_each_domain_on_its_own_edges() {
    let d = design(
        "module Pair(in a:clock,in b:clock,in rst:reset,out x:bit @p,out y:bit @n){
        domain p = rising(a) reset async_sync high(rst)
        domain n = falling(b) reset async_sync high(rst)
        sync p { reg first:bit=0 next first=1 drive x=first }
        sync n { reg second:bit=1 next second=0 drive y=second }
    }",
    );
    let mut sim = EventInterpreter::new(&d).unwrap();
    for (input, expected) in [
        ("011", "01"),
        ("010", "01"),
        ("110", "01"),
        ("010", "01"),
        ("110", "01"),
        ("000", "01"),
        ("110", "11"),
        ("100", "11"),
        ("110", "11"),
        ("100", "10"),
        ("101", "01"),
    ] {
        assert_eq!(
            sim.event(&pins("a b rst", input)).unwrap(),
            outputs("x y", expected),
            "{input}"
        );
    }
}

#[test]
fn uninitialized_release_chain_cannot_bypass_reset_or_advance_the_source() {
    let d = design(include_str!("../examples/clocks/level.xum"));
    let mut sim = EventInterpreter::new(&d).unwrap();
    let event = |s| pins("clk_src clk_dst rst_src rst_dst_n data_in", s);
    sim.event(&event("01011")).unwrap();
    assert_eq!(
        sim.event(&event("10011")).unwrap_err().code,
        "E_UNINITIALIZED"
    );
    assert_eq!(
        sim.event(&event("01001")).unwrap(),
        outputs("held_out seen_out", "x0")
    );
}

#[test]
fn unreset_synchronizer_keeps_two_distinct_stages() {
    let d = design(
        "module Pin(in clk:clock,in pin:bit @async,out q:bit @rx){
        domain rx = rising(clk) reset none
        sync rx { sync_level clean = pin drive q = clean }
    }",
    );
    let mut sim = EventInterpreter::new(&d).unwrap();
    for (input, expected) in [
        ("01", "x"),
        ("11", "x"),
        ("00", "x"),
        ("10", "1"),
        ("00", "1"),
        ("10", "0"),
    ] {
        assert_eq!(
            sim.event(&pins("clk pin", input)).unwrap(),
            outputs("q", expected)
        );
    }
}

#[test]
fn unknown_is_tracked_per_bit_through_slices_logic_and_state() {
    let d = design(
        "module Word(in clk:clock, in d:bit @r, out hi:bit @r, out lo:bit @r,
        out zero:bit @r, out one:bit @r, out same:bit @r, out neq:bit @r, out sum:uint[2] @r){
        domain r = rising(clk) reset none
        sync r {
            reg word:uint[2]
            let top = bit_at(word,1)
            next word = cat(bit_at(word,0),d)
            drive hi = top
            drive lo = bit_at(word,0)
            drive zero = top & 0
            drive one = top | 1
            drive same = top ? d : d
            drive neq = word != 0
            drive sum = word +% 1
        }
    }",
    );
    let mut sim = EventInterpreter::new(&d).unwrap();
    for (input, expected) in [
        ("01", "xx011xx"),
        ("11", "x10111x"),
        ("00", "x10101x"),
        ("10", "1001013"),
    ] {
        assert_eq!(
            sim.event(&pins("clk d", input)).unwrap(),
            outputs("hi lo zero one same neq sum", expected)
        );
    }
}

#[test]
fn implicit_steps_keep_the_synchronous_reset_contract() {
    for src in [
        include_str!("../examples/clocks/both.xum"),
        include_str!("../examples/clocks/high.xum"),
        include_str!("../examples/clocks/phases.xum"),
        include_str!("../experiments/stage6b/fixtures/async_high.xum"),
        "module R(in clk:clock,out q:bit @d){domain d=rising(clk) reset none
         sync d {reg s:bit next s=1 drive q=s}}",
    ] {
        let d = design(src);
        assert!(matches!(Interpreter::new(&d), Err(e) if e.code == "E_TARGET"));
        EventInterpreter::new(&d).unwrap();
    }
}

#[test]
fn purely_combinational_domain_does_not_create_a_release_chain() {
    let d = design(
        "module Wire(in clk:clock,in rst:reset,in d:bit @core,out q:bit @core){
        domain core = rising(clk) reset async_sync high(rst)
        sync core { drive q = d }
    }",
    );
    let mut sim = EventInterpreter::new(&d).unwrap();
    for (input, expected) in [("001", "1"), ("101", "1"), ("100", "0")] {
        assert_eq!(
            sim.event(&pins("clk rst d", input)).unwrap(),
            outputs("q", expected)
        );
    }
}
#[test]
fn clock_only_replay_tracks_mask_changes_and_input_edits_without_edges() {
    for width in [1, 64, 129] {
        let d = design(&format!(
            "module Probe(in clk:clock,in d:uint[{width}] @p,out y:uint[{width}] @p){{
                domain p = rising(clk) reset none
                sync p {{ reg saved:uint[{width}] next saved=d drive y=saved ^ d }}
            }}"
        ));
        let mut sim = EventInterpreter::new(&d).unwrap();
        for (input, expected) in [
            ("00", "x"),
            ("00", "x"),
            ("10", "0"), // Only the unknown mask changes on the first edge.
            ("11", "1"),
            ("01", "1"),
            ("01", "1"),
            ("11", "0"),
            ("10", "1"),
            ("00", "1"),
            ("10", "0"),
        ] {
            assert_eq!(
                sim.event(&pins("clk d", input)).unwrap(),
                outputs("y", expected),
                "width {width}, input {input}"
            );
        }
    }
}

#[test]
fn repeated_clock_only_events_snapshot_all_sources_before_swapping() {
    let d = design(
        "module Swap(in c:clock,in rst:reset,out x:bit @p,out y:bit @p){
            domain p = rising(c) reset sync high(rst)
            sync p { reg a:bit=0 reg b:bit=1 next a=b next b=a drive x=a drive y=b }
        }",
    );
    let mut sim = EventInterpreter::new(&d).unwrap();
    for (input, expected) in [
        ("01", "xx"),
        ("11", "01"),
        ("00", "01"),
        ("10", "10"),
        ("10", "10"),
        ("00", "10"),
        ("10", "01"),
        ("00", "01"),
        ("10", "10"),
        ("01", "10"),
        ("11", "01"),
    ] {
        assert_eq!(
            sim.event(&pins("c rst", input)).unwrap(),
            outputs("x y", expected)
        );
    }
}
