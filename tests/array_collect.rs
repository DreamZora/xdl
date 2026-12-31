#![cfg(all(feature = "static-generate", feature = "named-data"))]

use xumi::{
    compile,
    project::Project,
    sim::{Interpreter, Values},
};

const GRID:&str="module grid(in word_in:uint[24],out result:Grid){
    struct Item { key:uint[3], flag:bit }
    array Grid[2,3]:Item
    for i in 2 {
        for j in 3 {
            let entry[1-i][2-j]=Item(key=slice(word_in, 4*(3*i+j)+3, 4*(3*i+j)+1), flag=bit_at(word_in,4*(3*i+j)))
        }
    }
    drive result=array_collect(Grid,entry)
}";

#[test]
fn packed_records_follow_coordinates_not_loop_order() {
    let design = compile("grid", GRID, &Values::new()).unwrap();
    let mut sim = Interpreter::new(&design).unwrap();
    let input = Values::from([("word_in".into(), 0x12ab34u32.into())]);
    assert_eq!(
        sim.step(&input).unwrap().after["result"],
        0x43ba21u32.into()
    );
    assert_eq!(
        design
            .signals
            .iter()
            .filter(|s| s.name.starts_with("entry$gen$"))
            .count(),
        6
    );
}

#[test]
fn changes_in_membership_and_type_have_precise_failures() {
    for (old, new, code, part) in [
        ("[2,3]", "[2,4]", "E_NAME", "entry[0][3]"),
        ("[2,3]", "[2,2]", "E_TYPE", "entry has 6"),
        ("[2,3]", "[6]", "E_NAME", "entry[0]"),
        ("Grid,entry", "Grid,word_in", "E_NAME", "generated let"),
        ("Grid,entry", "Grid,entry[0][0]", "E_TYPE", "generated let"),
        (":Item\n", ":uint[4]\n", "E_TYPE", "entry[0][0]"),
        ("[2,3]", "[1024,128]", "E_LIMIT", "pieces"),
    ] {
        let err = compile("grid", &GRID.replace(old, new), &Values::new()).unwrap_err();
        assert_eq!(err.code, code, "{err:?}");
        assert!(err.message.contains(part), "{err:?}");
    }
}

#[test]
fn collection_is_an_ordinary_typed_expression_in_a_hot_project() {
    let src = "module collect[N:pos=13](in data:sint[3],out result:Row){
        array Row[N]:sint[3]
        for i in N {let item[i]=data}
        drive result=array_collect(Row,item)
    }";
    let mut project = Project::default();
    for n in [13, 1, 7, 13] {
        let files = [("t".into(), src.to_string())].into();
        let args = Values::from([("N".into(), (n as u32).into())]);
        let build = project.build(&files, "t", &args).unwrap();
        let mut sim = build.simulation_plan().unwrap().interpreter().unwrap();
        let v = sim
            .step(&Values::from([("data".into(), 5u32.into())]))
            .unwrap();
        let expected = (0..n).fold(0u64, |a, _| (a << 3) | 5);
        assert_eq!(v.after["result"], expected.into());
    }
}

#[cfg(feature = "pure-functions")]
#[test]
fn local_callable_keeps_precedence() {
    compile(
        "f",
        "module f(in d:bit,out y:bit){
        fn array_collect(x:bit,t:bit)->bit {return x & t}
        drive y=array_collect(d,d)
    }",
        &Values::new(),
    )
    .unwrap();
}

#[test]
fn repeated_selects_share_evaluation_not_source_coordinates() {
    let src = "module picks(in pick:bit,in a:uint[65],in b:uint[65],out result:Pair){
        array Pair[2]:uint[65]
        for i in 2 {let item[i]=pick ? a : b}
        drive result=array_collect(Pair,item)
    }";
    let files = [("p".into(), src.to_string())].into();
    let mut project = Project::default();
    let build = project.build(&files, "p", &Values::new()).unwrap();
    let plan = build
        .probed_simulation_plan(&["picks.item$gen$0".into(), "picks.item$gen$1".into()])
        .unwrap();
    let mut sim = plan.interpreter().unwrap();
    assert_eq!(sim.instruction_count(), 2); // one select and one concatenation
    for pick in 0..=1u32 {
        let pins = Values::from([
            ("pick".into(), pick.into()),
            ("a".into(), 7u32.into()),
            ("b".into(), 3u32.into()),
        ]);
        let value = if pick == 1 { 7u32 } else { 3 };
        let observed = sim.step(&pins).unwrap();
        for pin in ["picks.item$gen$0", "picks.item$gen$1"] {
            assert_eq!(observed.after[pin], value.into());
        }
        #[cfg(feature = "llvm-orc")]
        assert_eq!(plan.orc().unwrap().step(&pins).unwrap(), observed);
    }
}
