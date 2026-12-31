//! A direct module input must see exactly the Xumi width, without a manual let.
use std::collections::BTreeMap;
use xumi::project::{Build, Project};

const TOP: &str = "module Top(in d: uint[8], in k: uint[4], out q: uint[8]) {
    inst u = Sub(x = EXPR)
    drive q = u.q
}";
const SUB: &str = "module Sub(in x: uint[8], out q: uint[8]) { drive q = x }";

fn build(top: &str, sub: &str) -> Build {
    let files = BTreeMap::from([
        ("Top.xum".into(), top.into()),
        ("Sub.xum".into(), sub.into()),
    ]);
    Project::default()
        .build(&files, "Top.xum", &Default::default())
        .unwrap()
}

#[test]
fn explicit_size_on_self_determined_composites_only() {
    for (expr, actual) in [
        ("d", "d"),
        ("0", "8'd0"),
        ("d +% 1", "8'(d + 8'd1)"),
        ("d & 7", "8'(d & 8'd7)"),
        ("bit_at(k,0) ? d : 0", "8'(1'(k >> 0) ? d : 8'd0)"),
        ("cat(slice(d,3,0), k)", "8'({4'(d >> 0), k})"),
    ] {
        let b = build(&TOP.replace("EXPR", expr), SUB);
        let sv = b.rtl("sv", false, false).unwrap();
        assert!(sv.contains(&format!(".x({actual}), .q(u$q)")), "{sv}");
        assert!(!b.rtl("v", false, false).unwrap().contains("'("));
    }
}

#[test]
fn a_real_caller_width_error_still_fails_before_rendering() {
    let sources = BTreeMap::from([
        ("Top.xum".into(), TOP.replace("EXPR", "k")),
        ("Sub.xum".into(), SUB.into()),
    ]);
    let err = Project::default()
        .build(&sources, "Top.xum", &Default::default())
        .err()
        .unwrap();
    assert_eq!(err.code, "E_TYPE");
    assert!(err.message.contains("for u.x"), "{err:?}");
}

#[cfg(feature = "word-ops")]
#[test]
fn port_map_tracks_the_actual_and_pin_after_the_cast() {
    let top = TOP.replace("EXPR", "shl(d, k)");
    let b = build(&top, SUB);
    for comments in [false, true] {
        let mut map = b.rtl_map(comments, false).unwrap();
        b.verify_rtl_map(&map, comments, false).unwrap();
        let pins = &map["definitions"]["Top"]["instances"]["u"]["pins"];
        let at = &pins["x"]["actual"];
        assert_eq!(at["line"], 2);
        let source = top.lines().nth(1).unwrap();
        assert_eq!(at["column"], source.find("shl").unwrap() + 1);
        for dialect in ["v", "sv"] {
            let text = b.rtl(dialect, comments, false).unwrap();
            for pin in ["x", "q"] {
                let loc = &pins[pin][dialect];
                let offset = |key: &str| loc[key].as_u64().unwrap() as usize - 1;
                let line = text.lines().nth(offset("line")).unwrap();
                assert_eq!(&line[offset("column")..offset("end_column")], pin);
                assert_eq!(line.contains("// xumi:2:"), comments);
                if dialect == "sv" {
                    assert!(line.contains(".x(8'("), "{line}");
                }
            }
        }
        map["definitions"]["Top"]["instances"]["u"]["pins"]["q"]["sv"]["column"] = 1.into();
        assert_eq!(
            b.verify_rtl_map(&map, comments, false).unwrap_err().code,
            "E_STALE_MAP"
        );
    }
}

#[cfg(all(feature = "word-ops", feature = "full-product"))]
mod matrix {
    use super::*;
    use std::fs;
    use std::path::PathBuf;
    use std::process::Command;
    use xumi::sim::{Interpreter, Values};

    // The high bits of z intentionally differ from the bits selected by slices.
    const PARENT: &str = "module Top(in d:uint[8], in k:uint[4], out q:uint[105]) {
        let z = cat(k,d)
        let shifted = shl(d,k)
        inst u = Sub(
            l = shl(d,k), r = shr(d,k), a = sar(d,k), ref_l = shifted,
            c = cat(slice(z,3,0),k), m = bit_at(k,0) ? slice(z,11,4) : d,
            band = slice(z,11,4) & d, bor = slice(z,11,4) | d, bx = slice(z,11,4) ^ d,
            prod = umul(k,slice(z,3,0)), signed_prod = smul(k,slice(d,3,0)),
            mixed = smul(slice(k,2,0),slice(d,4,0)),
            nested = smul(k,k) +% d, flag = bit_at(z,10) ^ bit_at(d,7))
        drive q = u.q
    }";
    const CHILD: &str = "module Sub(in l:uint[8],in r:uint[8],in a:uint[8],in ref_l:uint[8],
        in c:uint[8],in m:uint[8],in band:uint[8],in bor:uint[8],in bx:uint[8],
        in prod:uint[8],in signed_prod:uint[8],in mixed:uint[8],
        in nested:uint[8],in flag:bit,out q:uint[105]) {
        let shifts = cat(cat(l,r),cat(a,ref_l))
        let fields = cat(cat(c,m),cat(band,bor))
        let products = cat(cat(bx,prod),cat(signed_prod,nested))
        drive q = cat(cat(shifts,fields),cat(products,cat(mixed,flag)))
    }";

    fn expected(d: u32, k: u32) -> u128 {
        let high = (k << 4) | (d >> 4);
        let signed4 = |n: u32| (((n & 15) ^ 8) as i32) - 8;
        let word = [
            d << k,
            d >> k,
            ((d as i8 as i32) >> k) as u32,
            d << k,
            (d << 4) | k,
            if k & 1 != 0 { high } else { d },
            high & d,
            high | d,
            high ^ d,
            k * (d & 15),
            (signed4(k) * signed4(d)) as u32,
            (signed4(k) * signed4(k)) as u32 + d,
            ((((k & 7) ^ 4) as i32 - 4) * (((d & 31) ^ 16) as i32 - 16)) as u32,
        ]
        .into_iter()
        .fold(0u128, |word, n| (word << 8) | u128::from(n & 255));
        (word << 1) | u128::from(((k >> 2) ^ (d >> 7)) & 1)
    }

    #[test]
    fn all_inputs_match_independent_integer_model() {
        let b = build(PARENT, CHILD);
        let graph = b.simulation_design().unwrap();
        let mut sim = Interpreter::new(&graph).unwrap();
        for d in 0..256u32 {
            for k in 0..16u32 {
                let inputs = Values::from([("d".into(), d.into()), ("k".into(), k.into())]);
                assert_eq!(
                    sim.step(&inputs).unwrap().after["q"],
                    expected(d, k).into(),
                    "{d} {k}"
                );
            }
        }
    }

    struct Work(PathBuf);
    impl Drop for Work {
        fn drop(&mut self) {
            fs::remove_dir_all(&self.0).unwrap();
        }
    }
    impl Work {
        fn run(&self, program: &str, args: &[&str]) -> String {
            let out = Command::new(program)
                .args(args)
                .current_dir(&self.0)
                .output()
                .unwrap();
            // In particular a successful hierarchy pass with a resizing warning fails.
            assert!(
                out.status.success() && out.stderr.is_empty(),
                "{program} {args:?}: {out:?}"
            );
            String::from_utf8(out.stdout).unwrap()
        }

        fn simulate(&self, design: &str, dialect: &str) {
            self.run(
                "iverilog",
                &[dialect, "-Wall", "-s", "tb", "-o", "run", "tb.v", design],
            );
            let output = self.run("vvp", &["run"]);
            assert_eq!(output.lines().count(), 4096);
            for (i, row) in output.lines().enumerate() {
                let d = i as u32 >> 4;
                let k = i as u32 & 15;
                assert_eq!(
                    row,
                    format!("{:027x}", expected(d, k)),
                    "{design}: d={d} k={k}"
                );
            }
        }
    }

    #[test]
    #[ignore = "requires Icarus Verilog, vvp and Yosys"]
    fn hierarchy_and_synthesis_are_warning_free_and_preserve_all_values() {
        let b = build(PARENT, CHILD);
        let work = Work(std::env::temp_dir().join(format!("xumi-ports-{}", std::process::id())));
        fs::create_dir(&work.0).unwrap();
        fs::write(
            work.0.join("tb.v"),
            "module tb;
            reg [7:0] d; reg [3:0] k; wire [104:0] q; integer i;
            Top dut(.d(d),.k(k),.q(q));
            initial for (i=0; i<4096; i=i+1) begin
                {d,k}=i[11:0]; #1; $display(\"%h\",q);
            end
        endmodule",
        )
        .unwrap();
        for (target, mode, flag) in [("sv", "-g2012", "-sv"), ("v", "-g2005", "")] {
            let path = format!("top.{target}");
            fs::write(work.0.join(&path), b.rtl(target, true, false).unwrap()).unwrap();
            work.simulate(&path, mode);
            let script = format!(
                "read_verilog {flag} {path}; hierarchy -check -top Top; proc; check -assert; \
                 synth -top Top; check -assert; write_verilog -noattr net.v"
            );
            work.run("yosys", &["-q", "-p", &script]);
            work.simulate("net.v", "-g2005");
        }
    }
}
