//! A path summary must never change the first failure of the ordinary walk.
use std::collections::BTreeMap;
use xumi::project::Project;
use xumi::Error;

type Files = BTreeMap<String, String>;
const BOARD: (&str, &str) = ("board", "timing for Top { clock a=10ns }");

fn tree(depth: usize, dual: bool, long: bool) -> Files {
    let mut files = Files::new();
    for i in 0..=depth {
        let name = if i == depth {
            "Top".into()
        } else {
            format!("L{i}")
        };
        let pins = if dual {
            ", in b:clock,in y:bit @rx,out q:bit @rx"
        } else {
            ""
        };
        let rx = if dual {
            "domain rx=rising(b) reset none"
        } else {
            ""
        };
        let mut body = String::new();
        let (mut x, mut y) = ("x".to_owned(), "y".to_owned());
        if i > 0 {
            let first = if long && i == depth {
                "u".repeat(600)
            } else {
                "u".into()
            };
            for call in [first, "v".to_owned()] {
                let extra = if dual {
                    format!(",b=b,y={y}")
                } else {
                    String::new()
                };
                body.push_str(&format!("inst {call}=L{}(a=a,x={x}{extra})\n", i - 1));
                x = format!("{call}.p");
                y = format!("{call}.q");
            }
        }
        let second = if dual {
            format!("sync rx {{drive q={y}}}")
        } else {
            String::new()
        };
        files.insert(
            name.clone(),
            format!(
                "module {name}(in a:clock,in x:bit @tx,out p:bit @tx{pins}){{
domain tx=rising(a) reset none
{rx}
sync tx {{
{body}drive p={x}
}}
{second}
}}"
            ),
        );
    }
    files
}

fn failure(files: &Files, timing: &[(&str, &str)]) -> Error {
    let Err(error) =
        Project::default().build_with_timing(files, "Top", &Default::default(), timing)
    else {
        panic!("oversized design was accepted");
    };
    error
}

#[test]
fn child_and_board_checks_keep_priority_over_path_overflow() {
    let mut files = tree(16, false, false);
    let path = ("site", "timing for Top.u { clock a=11ns }");
    let e = failure(&files, &[BOARD, path]);
    assert_eq!(e.code, "E_TIMING_CONFLICT");
    assert_eq!(e.source.as_deref(), Some("site"));
    assert_eq!(e.context.unwrap().instance.as_deref(), Some("Top.u"));
    files.insert(
        "L15".into(),
        files["L15"].replace("domain tx", "timing clock a=11ns\ndomain tx"),
    );
    let e = failure(&files, &[BOARD]);
    assert_eq!(e.code, "E_TIMING_CONFLICT");
    assert_eq!(e.source.as_deref(), Some("L15"));
    let e = failure(
        &files,
        &[BOARD, ("other", "timing for Top { clock a=12ns }")],
    );
    assert_eq!(e.code, "E_TIMING_CONFLICT");
    assert_eq!(e.source.as_deref(), Some("other"));
}

#[test]
fn huge_dag_saturates_without_wrapping_or_expanding_unconstrained_projects() {
    let files = tree(70, false, false);
    let plain = Project::default()
        .build(&files, "Top", &Default::default())
        .unwrap();
    assert!(plain.timing.bindings.is_empty());
    let error = failure(&files, &[BOARD]);
    assert_eq!(error.code, "E_LIMIT");
    assert!(error.message.contains("65537 paths"));
}

#[test]
#[ignore = "materializes the reference walk up to the original budgets"]
fn preflight_agrees_with_full_walk_at_both_limits() {
    for long in [false, true] {
        let files = tree(16, false, long);
        let fast = failure(&files, &[BOARD]);
        // This extra, satisfied module constraint forces the reference walk.
        let slow = failure(
            &files,
            &[BOARD, ("module", "timing for L15 { clock a=10ns }")],
        );
        assert_eq!(fast.code, "E_LIMIT");
        assert_eq!(fast.message, slow.message);
        assert_eq!(fast.source, slow.source);
        assert_eq!(fast.at, slow.at);
        assert_eq!(
            fast.context.as_ref().unwrap().instance,
            slow.context.as_ref().unwrap().instance
        );
        assert_eq!(fast.message.contains("65537 paths"), !long);
        if !long {
            assert_eq!(fast.context.unwrap().instance.as_deref(), Some("Top.v.u"));
        }
    }
}

#[test]
#[ignore = "materializes 65536 clock pins before the path count overflows"]
fn a_pin_limit_can_precede_both_path_limits() {
    let files = tree(16, true, false);
    let e = failure(
        &files,
        &[("board", "timing for Top { clock a=10ns clock b=10ns }")],
    );
    assert_eq!(e.code, "E_LIMIT");
    assert!(e.message.contains("connected clock pins"));
    assert!(e.message.contains("pin 65537"));
}
