//! A const fn can size a module but can never observe hardware state.
use num_bigint::BigUint;
use std::collections::BTreeMap;
use xumi::{compile, ir::Op, sim::Interpreter};

fn error(text: &str, code: &str) -> xumi::Error {
    let e = compile("test.xum", text, &BTreeMap::new()).unwrap_err();
    assert_eq!(e.code, code, "{e:?}");
    e
}

fn value(text: &str, n: u32) -> BigUint {
    let d = compile("test.xum", text, &BTreeMap::from([("N".into(), n.into())])).unwrap();
    assert!(d.nodes.iter().all(|node| matches!(node.op, Op::Const(_))));
    Interpreter::new(&d)
        .unwrap()
        .step(&BTreeMap::new())
        .unwrap()
        .after["q"]
        .clone()
}

#[test]
fn functions_are_closed_and_validated_before_any_call() {
    for (code, body) in [
        ("E_CONST", "return N"),
        ("E_CONST", "return signal"),
        ("E_CONST", "return bit_at(n,0)"),
        ("E_CONST", "return n > 0"),
        ("E_CONST", "return n == 0 ? 0 : n == 2"),
        ("E_CONST", "return n == 0 ? 0 : hidden"),
        ("E_CALL", "return typo(n)"),
        ("E_CALL", "return $ceil_div(n)"),
        ("E_DUP", "let n = n return n"),
        ("E_CONST_CYCLE", "return n == 0 ? 0 : f(n - 1)"),
    ] {
        let text =
            format!("module T[N:pos=3](in signal:bit) {{const fn f(n:nat)->nat {{{body}}}}}");
        error(&text, code);
    }
    let e = error(
        "module T(in signal:bit) {
        const fn f(n:nat)->nat {return g(n)}
        const fn g(n:nat)->nat {return f(n)} }",
        "E_CONST_CYCLE",
    );
    assert!(e.message.contains("f -> g -> f"));
}

#[test]
fn defaults_forward_calls_and_explicit_arguments_preserve_precision() {
    let source =
        "module T[N:pos=4, W:pos=$uint_bits(aligned(N,4)), const SIZE=aligned(N,4)](out q:uint[W])
        where aligned(N,4) >= N {
        const fn aligned(n:nat, stride:pos) -> nat {
            let blocks = $ceil_div(n,stride)
            return bytes(blocks, stride)
        }
        const fn bytes(k:nat, stride:pos) -> nat { return k * stride }
        drive q = SIZE
    }";
    for n in (1..34u32).chain([65536, u32::MAX]) {
        assert_eq!(
            value(source, n),
            BigUint::from(u64::from(n).div_ceil(4) * 4)
        );
    }
    let invalid = source.replace("aligned(N,4)", "aligned(N,0)");
    let e = compile("t", &invalid, &BTreeMap::from([("W".into(), 8u8.into())])).unwrap_err();
    assert_eq!(e.code, "E_PARAM");
    assert!(e.message.contains("stride=0") && e.message.contains("called at 1:"));
}

#[test]
fn bool_has_no_implicit_integer_or_wire_conversion() {
    let source = "module T[N:pos=3](out q:uint[8]) {
        const fn safe(a:nat,b:nat) -> nat {
            let nz = nonzero(b)
            return !nz ? 7 : a/b
        }
        const fn nonzero(k:nat) -> bool { return k != 0 }
        const fn choose(condition:bool, x:nat)->nat {return condition ? x : 1}
        drive q=choose(nonzero(N),safe(N,N-1))
    }";
    assert_eq!(value(source, 1), 7u32.into());
    assert_eq!(value(source, 2), 2u32.into());
    let fault = error(source, "E_DIV");
    assert_eq!(fault.at.line, 4);
    assert!(fault.message.contains("safe(a=3, b=2)"));
    for expr in [
        "nonzero(N)",
        "choose(1,N)",
        "nonzero(N) ? 1 : 0",
        "safe(nonzero(N),N)",
    ] {
        error(
            &source.replace("choose(nonzero(N),safe(N,N-1))", expr),
            "E_CONST",
        );
    }
    assert_eq!(
        value(&source.replace("nonzero(N),safe(N,N-1)", "N == 1, 5"), 2),
        1u32.into()
    );
    error(
        "module T(in x:bit,out y:bit) {const fn ident(n:nat)->nat{return n} drive y=ident(x)}",
        "E_CONST",
    );
    error(
        "module T(out y:bit) {const fn f(n:nat)->pos{return n} drive y=f(0)}",
        "E_RANGE",
    );
}

#[test]
fn generated_calls_and_local_names_obey_their_own_namespaces() {
    let source = "module T[N:pos=5, const V=bits(N)](out q:uint[$uint_bits(V)]) {
        const fn bits(n:nat)->nat {return n + 2}
        const fn double(n:nat)->nat {return $packed_width(uint[2 * n])}
        drive q = double(N) - 3
    }";
    assert_eq!(value(source, 5), 7u32.into());
    error(
        &source.replace("const V=bits(N)", "const V=bits(N,2)"),
        "E_CALL",
    );
    #[cfg(feature = "pure-functions")]
    error(
        "module T(in x:bit) {
        const fn same(n:nat)->nat{return n}
        fn same(x:bit)->bit {return x}
    }",
        "E_DUP",
    );
    #[cfg(feature = "static-generate")]
    {
        let generated = "module T[N:pos=3](out q:uint[8]) {
            const fn first(i:nat)->bool{return i == 0}
            for i in N {
                if first(i) { let a[i]:uint[8] = 0 }
                else { let a[i]:uint[8] = $packed_width(uint[i]) }
            }
            drive q=a[N-1]
        }";
        for n in [1, 3, 9] {
            let d = compile("t", generated, &BTreeMap::from([("N".into(), n.into())])).unwrap();
            assert_eq!(
                Interpreter::new(&d)
                    .unwrap()
                    .step(&BTreeMap::new())
                    .unwrap()
                    .after["q"],
                BigUint::from(n - 1u32)
            );
        }
    }
}

fn chain(depth: usize, twice: bool) -> String {
    let mut s = String::from("module T[N:pos=1](out q:bit) {const fn f0(x:nat)->nat { return x }");
    for i in 1..depth {
        let child = format!("f{}(x)", i - 1);
        let op = if twice {
            format!("{child}+{child}")
        } else {
            child
        };
        s.push_str(&format!("\nconst fn f{i}(x:nat)->nat {{ return {op} }}"));
    }
    s + &format!("\ndrive q=f{}(0) }}", depth - 1)
}

#[test]
fn bounded_evaluation_even_with_repeated_identical_calls() {
    assert_eq!(value(&chain(64, false), 1), BigUint::default());
    error(&chain(65, false), "E_LIMIT");
    assert_eq!(value(&chain(20, true), 1), BigUint::default());
    let e = error(&chain(21, true), "E_LIMIT");
    assert!(e.message.contains("steps"));
    let mut powers = String::from("module T(out q:bit) {const V0=2");
    for i in 1..=20 {
        powers.push_str(&format!("\nconst V{i}=V{} * V{}", i - 1, i - 1));
    }
    let e = error(&(powers + " drive q=0 }"), "E_LIMIT");
    assert!(e.message.contains("bits"));
    assert_eq!(e.at.line, 21);
}

#[test]
fn diagnostics_point_at_the_taken_arm_and_failing_operation() {
    let source = "module T(out y:bit) {
        const fn f(n:nat)->pos {return n>2 ? 0 : 9}
        drive y=f(5)
    }";
    let bad = error(source, "E_RANGE");
    let line = source.lines().nth(bad.at.line - 1).unwrap();
    assert_eq!(&line[bad.at.column - 1..bad.at.end_column - 1], "0");
    let guard = "module T[N:pos=5](out y:bit) where f(N)==2 {
        const fn f(n:pos)->nat {return n/2}
        drive y=0
    }";
    let e = error(guard, "E_CONSTRAINT");
    assert_eq!(e.at.line, 2);
    assert!(e.message.contains("f(n=5)"));
    assert_eq!(e.context.unwrap().secondary.unwrap().1.line, 1);
    #[cfg(feature = "interfaces")]
    error(
        "module T(source io:f){const fn f(n:nat)->nat{return n+1}
        interface f {out data:uint[f(2)]} drive io.data=f(2)}",
        "E_DUP",
    );
    #[cfg(feature = "static-generate")]
    error(
        "module T(out y:bit) {const fn f(n:nat)->nat{return n}
        for i in 1 {let f[i]:bit=0} drive y=f[0]}",
        "E_DUP",
    );
}
