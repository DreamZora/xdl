//! Only the image consumer and its transitive callers are invalidated.
//! Compare actual immutable definitions as well as the independently rebuilt IR.
use num_bigint::BigUint;
use std::collections::BTreeMap;
use std::sync::Arc;
use xumi::project::{Build, Project};

type Files = BTreeMap<String, String>;

const ROM: &str = "module Table(in c:clock, in r:bit, in addr:uint[2], out word:uint[8]) {
    sync rising(c) reset high(r) {
        rom cells: uint[8] depth 3 init CODE
        port data = read_now(cells, addr)
        drive word = data
    }
}";

fn hierarchy() -> Files {
    let layer = "module Layer(in c:clock, in r:bit, in addr:uint[2], out q:uint[8]) {
        sync rising(c) reset high(r) {
            inst reader=Table(c=c,r=r,addr=addr)
            drive q=reader.word
        }
    }";
    let top = "module Top(in c:clock, in r:bit, in addr:uint[2], out q:uint[8]) {
        sync rising(c) reset high(r) {
            inst a=Layer(c=c,r=r,addr=addr)
            inst b=Layer(c=c,r=r,addr=0)
            inst side=Other(c=c,r=r,addr=addr)
            drive q=a.q ^ b.q ^ side.word
        }
    }";
    Files::from([
        ("top".into(), top.into()),
        ("layer".into(), layer.into()),
        ("table".into(), ROM.into()),
        (
            "side".into(),
            ROM.replace("Table", "Other").replace("CODE", "DATA"),
        ),
    ])
}

fn images() -> Files {
    Files::from([
        (
            "CODE".into(),
            "// in address order\r\n  0a // first\n\nB0\nff".into(),
        ),
        ("DATA".into(), "0\n0\n0\n".into()),
    ])
}

fn build(project: &mut Project, files: &Files, images: &Files) -> xumi::Result<Build> {
    project.build_with_images(files, "top", &Default::default(), &[], images)
}

fn compare(project: &mut Project, files: &Files, images: &Files) -> Build {
    let warm = build(project, files, images).unwrap();
    let cold = build(&mut Project::default(), files, images).unwrap();
    assert_eq!(warm.order, cold.order);
    assert_eq!(warm.signature(), cold.signature());
    assert_eq!(warm.dump(), cold.dump());
    warm
}

fn words(b: &Build, key: &str) -> Vec<BigUint> {
    let m = &b.definitions[key].design.memories[0];
    assert!(m.write.is_none());
    assert_eq!(m.init_at.unwrap().line, 3);
    m.initial.as_ref().unwrap().to_vec()
}

#[test]
fn image_replacement_and_rollback_rebuild_only_the_changed_cone() {
    let mut p = Project::default();
    let files = hierarchy();
    let mut data = images();
    let a = compare(&mut p, &files, &data);
    let initial = [10u32, 176, 255].map(BigUint::from);
    assert_eq!(words(&a, "Table"), initial);
    assert_eq!(words(&a, "Other"), [0u32; 3].map(BigUint::from));
    assert_eq!(a.order, ["Table", "Layer", "Other", "Top"]);
    let same = compare(&mut p, &files, &data);
    assert!(same.rebuilt.is_empty());
    assert!(Arc::ptr_eq(&a.definitions["Top"], &same.definitions["Top"]));

    data.insert("CODE".into(), "a\nb0\nfe".into());
    let b = compare(&mut p, &files, &data);
    assert_eq!(words(&b, "Table"), [10u32, 176, 254].map(BigUint::from));
    assert_eq!(words(&a, "Table"), initial);
    assert_eq!(b.rebuilt, ["Table", "Layer", "Top"]);
    assert_eq!(b.reused, ["Other"]);
    for key in &a.order {
        assert_eq!(
            Arc::ptr_eq(&a.definitions[key], &b.definitions[key]),
            key == "Other"
        );
    }
    assert_eq!(a.signature(), b.signature());
    assert_ne!(a.dump(), b.dump());

    let restored = compare(&mut p, &files, &images());
    assert_eq!(restored.rebuilt, ["Table", "Layer", "Top"]);
    assert_eq!(restored.dump(), a.dump());
    let mut data = images();
    data.insert("DATA".into(), "0\n1\n0".into());
    let side = compare(&mut p, &files, &data);
    assert_eq!(side.rebuilt, ["Other", "Top"]);
    assert!(Arc::ptr_eq(
        &side.definitions["Table"],
        &restored.definitions["Table"]
    ));
    assert_eq!(words(&side, "Other"), [0u32, 1, 0].map(BigUint::from));
}

#[test]
fn bad_images_keep_the_prior_snapshot_and_locate_the_source() {
    let mut project = Project::default();
    let files = hierarchy();
    let good = compare(&mut project, &files, &images());
    for (input, line) in [
        ("", 1),
        ("0\n1\n", 3),
        ("0\n1\n2\n3", 4),
        ("00\n  100\n11", 2),
        ("00\n  0x1\n11", 2),
        ("// label\n00\n\n1 1\n11", 4),
        ("f\n1\nzz", 3),
    ] {
        let mut data = images();
        data.insert("CODE".into(), input.to_owned());
        let e = build(&mut project, &files, &data).unwrap_err();
        let cold = build(&mut Project::default(), &files, &data).unwrap_err();
        assert_eq!(format!("{e:?}"), format!("{cold:?}"));
        assert_eq!(e.code, "E_IMAGE", "{e:?}");
        assert_eq!(e.source.as_deref(), Some("CODE"), "{e:?}");
        assert_eq!(e.at.line, line);
        let ctx = e.context.unwrap();
        assert_eq!(ctx.instance.as_deref(), Some("Top.a.reader"));
        let (path, site) = ctx.secondary.unwrap();
        assert_eq!(path, "table");
        assert_eq!(
            site,
            good.definitions["Table"].design.memories[0]
                .init_at
                .unwrap()
        );
        let repair = compare(&mut project, &files, &images());
        assert!(repair.rebuilt.is_empty());
        assert!(Arc::ptr_eq(
            &repair.definitions["Top"],
            &good.definitions["Top"]
        ));
    }
    let mut missing = images();
    missing.remove("CODE");
    let e = build(&mut project, &files, &missing).unwrap_err();
    assert_eq!(
        (e.code, e.source.as_deref(), e.at.line),
        ("E_IMAGE", Some("table"), 3)
    );

    // Table and Layer have already rebuilt when the later sibling fails.
    let mut mixed = images();
    mixed.insert("CODE".into(), "1\n2\n3".into());
    mixed.insert("DATA".into(), "x\n0\n0".into());
    let e = build(&mut project, &files, &mixed).unwrap_err();
    assert_eq!((e.code, e.source.as_deref()), ("E_IMAGE", Some("DATA")));
    let restored = compare(&mut project, &files, &images());
    assert!(restored.rebuilt.is_empty());
    assert!(Arc::ptr_eq(
        &restored.definitions["Table"],
        &good.definitions["Table"]
    ));
}

#[test]
fn only_rom_requires_an_image_and_only_ram_allows_a_writer() {
    let mut p = Project::default();
    let mut files = Files::from([("top".into(), ROM.replace(" init CODE", ""))]);
    let no_image = build(&mut p, &files, &Files::new()).unwrap_err();
    assert_eq!(no_image.code, "E_IMAGE");

    let write = ROM.replace("drive word", "write cells(addr, 255, 1) drive word");
    files.insert("top".into(), write.clone());
    let zeros = Files::from([("CODE".into(), "0\n00\n0".into())]);
    let e = build(&mut p, &files, &zeros).unwrap_err();
    assert_eq!(e.code, "E_RAM");
    let ram = write.replace("rom cells", "ram cells");
    files.insert("top".into(), ram.clone());
    let initialized = compare(&mut p, &files, &zeros);
    let bank = &initialized.root().design.memories[0];
    assert!(bank.write.is_some());
    assert_eq!(bank.image.as_deref(), Some("CODE"));
    assert_eq!(
        bank.initial.as_deref().unwrap(),
        [0u32; 3].map(BigUint::from)
    );
    files.insert("top".into(), ram.replace(" init CODE", ""));
    let unknown = compare(&mut p, &files, &Files::new());
    let bank = &unknown.root().design.memories[0];
    assert!(bank.write.is_some() && bank.initial.is_none() && bank.image.is_none());
    assert_ne!(unknown.dump(), initialized.dump());
}

#[test]
fn only_registered_read_breaks_a_hierarchical_address_loop() {
    let mut files = hierarchy();
    let feedback = files["top"].replace(
        "a=Layer(c=c,r=r,addr=addr)",
        "a=Layer(c=c,r=r,addr=slice(a.q,1,0))",
    );
    files.insert("top".into(), feedback);
    let mut p = Project::default();
    let data = images();
    for mode in ["read_old", "read_new"] {
        files.insert(
            "table".into(),
            ROM.replace("rom cells", "ram cells").replace(
                "read_now(cells, addr)",
                &format!("{mode}(cells, addr, 1) write cells(0, 1, 1)"),
            ),
        );
        let valid = compare(&mut p, &files, &data);
        assert_eq!(valid.root().design.instances.len(), 3);
        files.insert("table".into(), ROM.into());
        let e = build(&mut p, &files, &data).unwrap_err();
        assert_eq!(e.code, "E_COMB_LOOP", "{e:?}");
        for site in ["Top.a.q", "Top.a.reader.data", "Top.a.addr", "table:"] {
            assert!(e.message.contains(site), "{site}: {e:?}");
        }
    }
}
