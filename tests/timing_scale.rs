//! Repeated specializations still have distinct roots, targets and failure sites.
use std::collections::BTreeMap;
use std::sync::Arc;
use xumi::project::{Build, Project};

type Sources = BTreeMap<String, String>;

const TOP: &str = "module Top(in a:clock, in b:clock, in x:bit @tx, in y:bit @rx,
    out p:bit @tx, out q:bit @rx) {
    domain tx = rising(a) reset none
    domain rx = rising(b) reset none
    sync tx { inst one = Leaf(clk=a, d=x) drive p=one.q }
    sync rx { inst two = Leaf(clk=b, d=y) drive q=two.q }
}";
const LEAF: &str = "module Leaf[HZ:pos=100000000](in clk:clock, in d:bit @core, out q:bit @core) {
    timing require hz(HZ) == frequency(clk)
    domain core = rising(clk) reset none
    sync core { drive q=d }
}";
const BOARD: (&str, &str) = ("board", "timing for Top { clock a=10ns clock b=10ns }");
const ALL: (&str, &str) = (
    "a",
    "timing for Leaf { clock clk=period(10ns,rise=0ns,fall=5ns) }",
);
const ONE: (&str, &str) = ("b", "timing for Top.one { clock clk=10ns }");
const ALSO: (&str, &str) = ("c", "timing for Leaf { clock clk=hz(HZ) }");

fn check(p: &mut Project, src: &Sources, files: &[(&str, &str)]) -> xumi::Result<Build> {
    p.build_with_timing(src, "top", &Default::default(), files)
}

#[test]
fn shared_clauses_do_not_share_roots_or_path_specific_sources() {
    let src = Sources::from([("top".into(), TOP.into()), ("leaf".into(), LEAF.into())]);
    let mut project = Project::default();
    let files = [ALSO, BOARD, ONE, ALL, ONE];
    let first = check(&mut project, &src, &files).unwrap();
    let bindings = &first.timing.bindings;
    assert_eq!(bindings.len(), 2);
    for (binding, root, expected) in [
        (&bindings[0], "a", vec!["leaf", "a", "b", "c"]),
        (&bindings[1], "b", vec!["leaf", "a", "c"]),
    ] {
        assert_eq!(binding.root_port, root);
        let names: Vec<_> = binding
            .checks
            .iter()
            .map(|c| c.origin.file.as_str())
            .collect();
        assert_eq!(names, expected);
        assert!(binding.checks[1].waveform.is_some());
        assert_eq!(
            binding.checks.last().unwrap().operand.as_deref(),
            Some("HZ")
        );
    }

    // The first site passes. Only the second site's actual root changed.
    for (b, code, file) in [
        (
            "clock b=period(10ns,rise=0ns,fall=6ns)",
            "E_TIMING_CONFLICT",
            "a",
        ),
        ("clock b=11ns", "E_TIMING_CONFLICT", "leaf"),
        ("", "E_TIMING_TARGET", "leaf"),
    ] {
        let board = BOARD.1.replace("clock b=10ns", b);
        let changed = [ALL, ONE, ALSO, ("board", &board)];
        let warm = check(&mut project, &src, &changed).unwrap_err();
        let cold = check(&mut Project::default(), &src, &changed).unwrap_err();
        assert_eq!(warm.code, code);
        assert_eq!(warm.source.as_deref(), Some(file));
        assert_eq!(warm.context.unwrap().instance.as_deref(), Some("Top.two"));
        assert_eq!((warm.message, warm.at), (cold.message, cold.at));
        let restored = check(&mut project, &src, &files).unwrap();
        assert!(Arc::ptr_eq(&first.timing, &restored.timing));
    }

    // A path file between two module files must fail before the later one.
    let path = ("b", "timing for Top.one { clock clk=12ns }");
    let later = ("c", "timing for Leaf { clock clk=13ns }");
    let bad = check(&mut project, &src, &[later, ALL, BOARD, path]).unwrap_err();
    assert_eq!(bad.source.as_deref(), Some("b"));
    assert_eq!(bad.context.unwrap().instance.as_deref(), Some("Top.one"));
}

fn tree(depth: usize, tails: usize) -> Sources {
    let mut src = Sources::new();
    for level in 0..=depth {
        let root = level == depth;
        let name = if root {
            "Top".into()
        } else {
            format!("L{level}")
        };
        let mut body = String::new();
        let (mut x, mut y) = ("x".to_owned(), "y".to_owned());
        if level > 0 {
            for i in 0..2 + if root { tails } else { 0 } {
                let unit = if i < 2 { level - 1 } else { 0 };
                body.push_str(&format!("inst u{i}=L{unit}(b=b,a=a,x={x},y={y})\n"));
                x = format!("u{i}.p");
                y = format!("u{i}.q");
            }
        }
        let text = format!(
            "module {name}(in b:clock,in a:clock,in x:bit @tx,in y:bit @rx,
    out p:bit @tx,out q:bit @rx) {{
    domain tx=rising(a) reset none
    domain rx=rising(b) reset none
    sync tx {{
{body}drive p={x}
    }}
    sync rx {{ drive q={y} }}
}}"
        );
        src.insert(if root { "top".into() } else { name }, text);
    }
    src
}

#[test]
fn pin_order_and_unconstrained_roots_are_independent_of_domain_order() {
    let sources = tree(2, 0);
    let mut p = Project::default();
    let all = check(&mut p, &sources, &[BOARD]).unwrap();
    assert_eq!(all.timing.bindings.len(), 12);
    for pair in all.timing.bindings.as_chunks::<2>().0 {
        assert_eq!(pair[0].instance, pair[1].instance);
        assert_eq!(pair[0].port, "a");
        assert_eq!(pair[1].port, "b");
    }
    let half = check(
        &mut p,
        &sources,
        &[("board", "timing for Top {clock b=10ns}")],
    )
    .unwrap();
    assert_eq!(half.timing.bindings.len(), 6);
    assert!(half.timing.bindings.iter().all(|pin| pin.root_port == "b"));
}

#[test]
#[ignore = "materializes 65536 two-domain bindings at each boundary"]
fn pin_limit_is_independent_of_the_site_count_and_reports_the_actual_caller() {
    // Depth 14 and two tails give exactly 32,768 sites. The next full
    // branch at depth 15 fails in L14, while still below the site limit.
    let mut p = Project::default();
    let exact = tree(14, 2);
    let pass = check(&mut p, &exact, &[BOARD]).unwrap();
    assert_eq!(pass.timing.bindings.len(), 65536);
    let error = check(&mut p, &tree(15, 0), &[BOARD]).unwrap_err();
    assert_eq!(error.code, "E_LIMIT");
    assert_eq!(error.source.as_deref(), Some("L14"));
    assert_eq!(error.at.line, 6);
    assert_eq!(
        error.context.unwrap().instance.as_deref(),
        Some("Top.u1.u0")
    );
    assert!(error.message.contains("Top.u1.u0.a (pin 65537)"));
    let restored = check(&mut p, &exact, &[BOARD]).unwrap();
    assert!(Arc::ptr_eq(&pass.timing, &restored.timing));
}
