//! A read-only request observes exactly one transaction. Interleave that API
//! with the regular owned API and keep old results live during later edits.
use std::collections::BTreeMap;
use std::sync::Arc;
use xumi::project::{Build, Project};

type Files = BTreeMap<String, String>;

fn project() -> Files {
    [
        (
            "top",
            "module Top(in d:bit,out q:bit){inst i=Leaf(d=d) drive q=i.q}",
        ),
        ("leaf", "module Leaf(in d:bit,out q:bit){drive q=d}"),
    ]
    .map(|(file, text)| (file.into(), text.into()))
    .into()
}

fn borrowed<'a>(p: &'a mut Project, files: &Files) -> xumi::Result<&'a Build> {
    p.build_with_libraries_ref(
        files,
        "top",
        &BTreeMap::new(),
        &[],
        &Files::new(),
        &Files::new(),
    )
}

#[test]
fn mixed_owned_and_borrowed_hits_reuse_indices_and_report_the_current_request() {
    let mut p = Project::default();
    let mut files = project();
    let fresh = borrowed(&mut p, &files).unwrap();
    assert_eq!(fresh.rebuilt, ["Leaf", "Top"]);
    assert!(fresh.reused.is_empty() && fresh.timing_rebound);
    // The session does not create a second owned table of Arc<Definition>.
    assert_eq!(Arc::strong_count(&fresh.definitions["Top"]), 1);
    let ptr = fresh.order.as_ptr();
    let hit = borrowed(&mut p, &files).unwrap();
    assert_eq!(hit.order.as_ptr(), ptr);
    assert_eq!(hit.reused, hit.order);
    assert!(hit.rebuilt.is_empty() && !hit.timing_rebound);
    let reuse = hit.reused.as_ptr();
    assert_eq!(borrowed(&mut p, &files).unwrap().reused.as_ptr(), reuse);
    let owned = p.build(&files, "top", &BTreeMap::new()).unwrap();
    let original = owned.rtl("sv", true, false).unwrap();
    assert_eq!(owned.reused, owned.order);
    assert!(owned.rebuilt.is_empty() && !owned.timing_rebound);
    assert_eq!(borrowed(&mut p, &files).unwrap().reused, owned.order);
    files.get_mut("top").unwrap().push_str(" // edit");
    let edited = borrowed(&mut p, &files).unwrap();
    assert_eq!(edited.reused, ["Leaf"]);
    assert_eq!(edited.rebuilt, ["Top"]);
    assert!(edited.timing_rebound);
    files.insert("leaf".into(), "module Leaf(out q:bit){drive q=bad}".into());
    assert_eq!(borrowed(&mut p, &files).unwrap_err().code, "E_NAME");
    files.insert("leaf".into(), project().remove("leaf").unwrap());
    let restored = borrowed(&mut p, &files).unwrap();
    assert_eq!(restored.reused, restored.order);
    assert!(restored.rebuilt.is_empty() && !restored.timing_rebound);
    assert!(Arc::ptr_eq(
        &owned.definitions["Leaf"],
        &restored.definitions["Leaf"]
    ));
    assert!(!Arc::ptr_eq(
        &owned.definitions["Top"],
        &restored.definitions["Top"]
    ));
    assert_eq!(owned.rtl("sv", true, false).unwrap(), original);
}

#[test]
fn timing_failure_and_rebinding_preserve_observations_and_existing_snapshots() {
    let mut p = Project::default();
    let files = Files::from([(
        "top".into(),
        include_str!("../examples/edge_detect/next.xum").to_owned(),
    )]);
    let timing = [("budget", "timing for EdgeDetect { clock clk = 50MHz }")];
    let params = BTreeMap::new();
    let old = p
        .build_with_timing(&files, "top", &params, &timing)
        .unwrap();
    assert_eq!(old.timing.clocks.len(), 1);
    let empty = Files::new();
    let reused = p
        .build_with_libraries_ref(&files, "top", &params, &timing, &empty, &empty)
        .unwrap();
    assert!(Arc::ptr_eq(&reused.timing, &old.timing));
    assert_eq!(reused.reused, ["EdgeDetect"]);
    assert!(reused.rebuilt.is_empty() && !reused.timing_rebound);
    assert!(p
        .build_with_libraries_ref(&files, "top", &params, &[("budget", "bad")], &empty, &empty)
        .is_err());
    let (again, _) = p.build_profiled(&files, "top", &params, &timing).unwrap();
    assert!(!again.timing_rebound && again.rebuilt.is_empty());
    assert_eq!(again.reused, ["EdgeDetect"]);
    let rebound = borrowed(&mut p, &files).unwrap();
    assert!(rebound.timing_rebound && rebound.timing.clocks.is_empty());
    assert_eq!(rebound.reused, ["EdgeDetect"]);
    assert_eq!(old.timing.clocks.len(), 1);
    assert!(old.timing_rebound && old.reused.is_empty());
}
