use std::collections::BTreeMap;
use xdl::project::{Build, Project};
use xdl::SavedMap;

fn unit() -> Build {
    let src = "module X(in a:uint[3], in b:uint[3], out q:uint[3]) { drive q = a ^ b }";
    Project::default()
        .build(
            &BTreeMap::from([("Unit.xdl".into(), src.into())]),
            "Unit.xdl",
            &Default::default(),
        )
        .unwrap()
}

#[test]
fn guard_direct_rejects_simulation_even_for_an_otherwise_valid_map() {
    let build = unit();
    for comments in [true, false] {
        let mut netmap = build.netmap(comments).unwrap();
        for stale in [false, true] {
            if stale {
                netmap["top"] = "changed".into();
            }
            let saved = SavedMap::parse(&netmap.to_string()).unwrap();
            assert!(saved.direct());
            let err = saved.verify(&build, comments, true).unwrap_err();
            assert_eq!(err.code, "E_TARGET");
            assert_eq!(err.source.as_deref(), Some("Unit.xdl"));
            assert_eq!(err.at, build.root().design.at);
            assert_eq!(err.message, "--sim-rtl does not apply to netmap");
        }
    }
}

#[test]
fn guard_direct_and_borrowed_maps_match_and_recover() {
    let build = unit();
    for comments in [true, false] {
        let current = build.netmap(comments).unwrap();
        let raw = build.netmap_text(comments).unwrap();
        assert_eq!(
            current,
            serde_json::from_str::<serde_json::Value>(&raw).unwrap()
        );
        build.verify_netmap(&current, comments).unwrap();
        let before = build.verify_netmap(&current, !comments).unwrap_err();
        let after = SavedMap::parse(&raw)
            .unwrap()
            .verify(&build, !comments, false)
            .unwrap_err();
        assert_eq!(before.code, "E_STALE_MAP");
        assert_eq!(before.message, after.message);
        assert_eq!(before.at, after.at);
        SavedMap::parse(&raw)
            .unwrap()
            .verify(&build, comments, false)
            .unwrap();
    }
}

#[test]
fn guard_two_dialects_observe_simulation_mode() {
    let build = unit();
    for comments in [false, true] {
        for sim in [false, true] {
            let map = build.rtl_map(comments, sim).unwrap();
            build.verify_rtl_map(&map, comments, sim).unwrap();
            let raw = map.to_string();
            let saved = SavedMap::parse(&raw).unwrap();
            assert!(!saved.direct());
            saved.verify(&build, comments, sim).unwrap();
            let before = build.verify_rtl_map(&map, comments, !sim).unwrap_err();
            let after = SavedMap::parse(&raw)
                .unwrap()
                .verify(&build, comments, !sim)
                .unwrap_err();
            assert_eq!(before.code, "E_STALE_MAP");
            assert_eq!(before.message, after.message);
            assert_eq!(before.at, after.at);
        }
    }
}
