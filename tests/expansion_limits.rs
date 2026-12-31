//! The compiled DAG stays small. Count expanded paths independently and vary
//! one resource at a time, including the last legal byte/record/site/check.
use std::collections::BTreeMap;
use xumi::project::{Build, Project};
use xumi::sim::EventInterpreter;

type Sources = BTreeMap<String, String>;
const TOP: &str = "top.xum";
const BOARD: (&str, &str) = ("board.xumt", "timing for Top { clock c = 10ns }");

#[derive(Default)]
struct Root {
    extend_a: usize,
    extend_y: usize,
    invert: usize,
    tails: Vec<String>,
}

// A full binary tree of depth d has 2^d leaves and 2^(d+1)-2 child paths.
// Chain each pair through x -> a -> b -> y so every output has a consumer.
fn tree(depth: usize, root: Root) -> Sources {
    fn wrap(name: &str, out: &str, body: &str) -> String {
        format!(
            "module {name}(in c:clock, in x:bit @d, out {out}:bit @d) {{
    domain d = rising(c) reset none
    sync d {{
{body}
    }}
}}"
        )
    }
    let mut src = Sources::from([("L0.xum".into(), wrap("L0", "y", "drive y=!!x"))]);
    let mut child = "L0".to_owned();
    for level in 1..=depth {
        let a = "a".repeat(if level == depth { 1 + root.extend_a } else { 1 });
        let mut body = format!("inst {a}={child}(c=c,x=x)\ninst b={child}(c=c,x={a}.y)\n");
        if level < depth {
            child = format!("L{level}");
            body.push_str("drive y=b.y");
            src.insert(format!("{child}.xum"), wrap(&child, "y", &body));
            continue;
        }
        let mut input = "b.y".to_owned();
        for tail in &root.tails {
            body.push_str(&format!("inst {tail}=L0(c=c,x={input})\n"));
            input = format!("{tail}.y");
        }
        let y = "y".repeat(1 + root.extend_y);
        let invert = "!".repeat(root.invert);
        body.push_str(&format!("drive {y}={invert}{input}"));
        src.insert(TOP.into(), wrap("Top", &y, &body));
    }
    src
}

fn rtl(build: &Build) -> [String; 2] {
    ["sv", "v"].map(|format| {
        let text = build.rtl(format, false, false).unwrap();
        assert_eq!(text.matches("module ").count(), build.definitions.len());
        text
    })
}

#[test]
fn controlled_tree_has_distinct_paths_and_a_shared_leaf() {
    let src = tree(3, Root::default());
    let build = Project::default()
        .build_with_timing(&src, TOP, &Default::default(), &[BOARD])
        .unwrap();
    assert_eq!(build.definitions.len(), 4);
    assert_eq!(build.timing.bindings.len(), 14);
    assert_eq!(build.timing.bindings.last().unwrap().instance, "Top.b.b.b");
    let flat = build.simulation_design().unwrap();
    assert_eq!(flat.nodes.len(), 3 * 15);
    assert_eq!(flat.signals.len(), 3 + 2 * 14);
    let mut sim = EventInterpreter::new(&flat).unwrap();
    for (c, x) in [(0u32, 0u32), (1, 1), (0, 0)] {
        let inputs = BTreeMap::from([("c".into(), c.into()), ("x".into(), x.into())]);
        assert_eq!(sim.event(&inputs).unwrap()["y"], Some(x.into()));
    }
    rtl(&build);
}

// Avoid dumping a million records if a guard stops working.
fn rejection<T>(result: xumi::Result<T>) -> xumi::Error {
    let Err(error) = result else {
        panic!("one over the limit was accepted")
    };
    error
}

#[test]
#[ignore = "materializes models at the simulation memory guards"]
fn simulation_records_and_names() {
    // Each leaf costs 7 records, each branch 9. Total R(d) = 16*2^d - 9.
    // Name estimate B(0)=4, B(d)=16+2*B(d-1)+4*R(d-1). Each extra
    // byte of root.a adds R(d-1)+2, each extra byte of root.y adds 1.
    for depth in [16, 13] {
        let mut project = Project::default();
        for (step, offset) in [-1, 0, 1, 0].into_iter().enumerate() {
            let root = if depth == 16 {
                Root {
                    invert: (9 + offset) as usize,
                    ..Root::default()
                }
            } else {
                // 3,276,820 + 974 * (65,527+2) + 6,798 = 64 MiB.
                Root {
                    extend_a: 974,
                    extend_y: (6798 + offset) as usize,
                    ..Root::default()
                }
            };
            let invert = root.invert;
            let src = tree(depth, root);
            let build = project.build(&src, TOP, &Default::default()).unwrap();
            let cold = Project::default()
                .build(&src, TOP, &Default::default())
                .unwrap();
            let shape = |b: &Build| {
                b.simulation_design()
                    .map(|d| (d.nodes.len(), d.signals.len()))
            };
            let result = shape(&build);
            if offset > 0 {
                let err = rejection(result);
                assert_eq!(err.code, "E_TARGET");
                assert_eq!(err.source.as_deref(), Some(TOP));
                assert!(err.message.contains("Top: simulation expansion"));
            } else {
                let paths = (2 << depth) - 2;
                let expected = (3 * (paths + 1) + invert, 3 + 2 * paths);
                assert_eq!(result.unwrap(), expected);
                if step == 3 {
                    assert_eq!(shape(&cold).unwrap(), expected);
                }
            }
            assert_eq!(rtl(&build), rtl(&cold));
        }
    }
}

#[derive(Clone, Copy, Debug)]
enum Budget {
    Sites,
    PathBytes,
    Checks,
}

impl Budget {
    fn input(self, offset: i32) -> (Sources, usize) {
        let mut root = Root::default();
        let (depth, sites) = match self {
            Budget::Sites => {
                let n = (2 + offset) as usize;
                root.tails = (0..n).map(|i| format!("t{i}")).collect();
                (15, 65534 + n)
            }
            Budget::PathBytes => {
                // Each level i costs 2^i * (3 + 2i) bytes. Lengthening
                // a affects 32767 paths, extending the tail only one.
                root.extend_a = 450;
                root.tails.push("t".repeat((448 + offset) as usize));
                (15, 65535)
            }
            Budget::Checks => (8, 510),
        };
        (tree(depth, root), sites)
    }
}

#[test]
#[ignore = "materializes the complete 65536-path and 16 MiB RTL sidecar indexes"]
fn rtl_path_index_is_complete_or_omitted_without_losing_edges() {
    for budget in [Budget::Sites, Budget::PathBytes] {
        let mut project = Project::default();
        for offset in [0, 1, 0] {
            let (src, sites) = budget.input(offset);
            let build = project.build(&src, TOP, &Default::default()).unwrap();
            let map = build.rtl_map(false, false).unwrap();
            let defs = map["definitions"].as_object().unwrap();
            let paths = map.get("paths").unwrap();
            if offset > 0 {
                assert!(paths.is_null(), "{budget:?}");
            } else {
                let index = paths.as_object().unwrap();
                assert_eq!(index.len(), sites + 1);
                assert_eq!(index["Top"], "Top");
                for (path, symbol) in index {
                    if path == "Top" {
                        continue;
                    }
                    let (parent, name) = path.rsplit_once('.').unwrap();
                    let caller = index[parent].as_str().unwrap();
                    assert_eq!(symbol, &defs[caller]["instances"][name]["definition"]);
                }
                if matches!(budget, Budget::PathBytes) {
                    let bytes = index.keys().map(String::len).sum::<usize>() - "Top".len();
                    assert_eq!(bytes, 16 << 20);
                }
            }
            // A client can still traverse every instance edge without the index.
            assert_eq!(defs.len(), build.definitions.len());
            for (name, unit) in &build.definitions {
                let calls = defs[name]["instances"].as_object().unwrap();
                assert_eq!(calls.len(), unit.design.instances.len());
                for call in &unit.design.instances {
                    assert_eq!(calls[&call.name]["definition"], call.definition);
                }
            }
        }
    }
}

#[test]
#[ignore = "materializes timing bindings and 65536 child constraints"]
fn timing_sites_names_and_constraints() {
    for budget in [Budget::Sites, Budget::PathBytes, Budget::Checks] {
        let mut project = Project::default();
        for (step, offset) in [-1, 0, 1, 0].into_iter().enumerate() {
            let mut files = vec![BOARD];
            let (all, extra);
            if matches!(budget, Budget::Checks) {
                let checks = |n| "clock c = 10ns\n".repeat(n);
                all = format!("timing for L0 {{\n{}}}", checks(255));
                extra = format!(
                    "timing for Top.b.b.b.b.b.b.b.b {{\n{}}}",
                    checks((256 + offset) as usize)
                );
                files.extend([("all.xumt", all.as_str()), ("last.xumt", extra.as_str())]);
            }
            let (src, sites) = budget.input(offset);
            let plain = Project::default()
                .build(&src, TOP, &Default::default())
                .unwrap();
            assert!(plain.timing.bindings.is_empty());
            let output = rtl(&plain);
            let result = project.build_with_timing(&src, TOP, &Default::default(), &files);
            if offset > 0 {
                let err = rejection(result);
                assert_eq!(err.code, "E_LIMIT");
                if matches!(budget, Budget::Checks) {
                    assert_eq!(err.source.as_deref(), Some("last.xumt"));
                    assert_eq!(
                        err.context.unwrap().instance.as_deref(),
                        Some("Top.b.b.b.b.b.b.b.b")
                    );
                    assert_eq!(err.at.line, 258);
                } else {
                    assert_eq!(err.source.as_deref(), Some(TOP));
                    assert!(err.message.contains("instance paths"));
                    let line = if matches!(budget, Budget::Sites) {
                        8
                    } else {
                        6
                    };
                    assert_eq!(err.at.line, line);
                }
                continue;
            }
            let build = result.unwrap();
            let bindings = &build.timing.bindings;
            assert_eq!(bindings.len(), sites, "{budget:?}");
            let bytes = bindings.iter().map(|b| b.instance.len()).sum::<usize>();
            let checks = bindings.iter().map(|b| b.checks.len()).sum::<usize>();
            match budget {
                Budget::Sites => assert!(bytes < 16 << 20),
                Budget::PathBytes => assert_eq!(bytes, ((16 << 20) + offset) as usize),
                Budget::Checks => assert_eq!(checks, (65536 + offset) as usize),
            }
            assert_eq!(rtl(&build), output);
            if step == 3 {
                assert!(!build.timing_rebound);
                let cold = Project::default()
                    .build_with_timing(&src, TOP, &Default::default(), &files)
                    .unwrap();
                assert_eq!(bindings.len(), cold.timing.bindings.len());
                for (a, b) in bindings.iter().zip(&cold.timing.bindings) {
                    assert_eq!(a.instance, b.instance);
                    assert_eq!(a.checks.len(), b.checks.len());
                }
            }
        }
    }
}
