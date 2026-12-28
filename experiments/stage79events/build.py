"""Add timing only to the temporary, Linux x86-64 stage 74 example."""
import argparse
import json
from pathlib import Path
import platform
import shutil
import subprocess

from ..stage74.report import require
from ..stage74probe import digest, replace_once

CLOCK = """
// Linux x86-64 clock_gettime(CLOCK_THREAD_CPUTIME_ID).
fn thread_ns() -> u128 {
    #[repr(C)]
    struct Timespec { sec: i64, nsec: i64 }
    unsafe extern "C" {
        fn clock_gettime(clock: i32, ts: *mut Timespec) -> i32;
    }
    let mut t = Timespec { sec: 0, nsec: 0 };
    // SAFETY: t is live and has the native Linux timespec layout.
    assert_eq!(unsafe { clock_gettime(3, &mut t) }, 0);
    t.sec as u128 * 1_000_000_000 + t.nsec as u128
}
"""


def patch(text):
    edits = [
        ("-> Result<Captures, String> {", "-> Result<(Captures, [u128; 4]), String> {"),
        ("    for (i, row) in rows.iter().enumerate() {", """
    let mut totals = [0u128; 4];
    for (i, row) in rows.iter().enumerate() {
        let start = Instant::now();
        let cpu = thread_ns();"""),
        ("        for value in slots {", """        let pivot = thread_ns();
        let copied = Instant::now();
        for value in slots {"""),
        ("    }\n    Ok(Captures {", """        let stop = thread_ns();
        totals[0] += (copied-start).as_nanos();
        totals[1] += pivot-cpu;
        totals[2] += copied.elapsed().as_nanos();
        totals[3] += stop-pivot;
    }
    Ok((Captures {"""),
        ("has_before: vec![false; rows.len()],\n    })",
         "has_before: vec![false; rows.len()],\n    }, totals))"),
        ("    let samples;", "    let samples;\n    let parts;\n    let cpu;"),
        ("        samples = events(&mut explicit, &rows)?;", """        cpu = thread_ns();
        (samples, parts) = events(&mut explicit, &rows)?;"""),
        ("        samples = replay(", "        cpu = thread_ns(); parts = [0; 4];\n        samples = replay("),
        ("    let ran = Instant::now();", "    let ran = Instant::now();\n    let kernel_cpu = thread_ns()-cpu;"),
        ('        "kernel_ns":', '''        "kernel_cpu_ns":kernel_cpu,
        "event_ns":parts[0], "event_cpu_ns":parts[1],
        "copy_ns":parts[2], "copy_cpu_ns":parts[3],
        "kernel_ns":''')]
    for old, new in edits:
        text = replace_once(text, old, new)
    return text+CLOCK


def build(original, out):
    require(platform.system() == "Linux" and platform.machine() == "x86_64", "requires Linux x86-64")
    out = out.resolve()
    out.mkdir(parents=True)
    manifest = json.loads((original/"probe.json").read_bytes())
    require(digest(original/"release/examples/stage74") == manifest["binary"], "unexpected probe")
    work = out/"snapshot"
    shutil.copytree(original/"snapshot", work)
    for file, sha in manifest["original"].items():
        expected = {"src/project.rs": manifest["project"], "examples/stage74.rs": manifest["probe"]}
        require(digest(work/file) == expected.get(file, sha), f"changed probe source {file}")
    path = work/"examples/stage74.rs"
    path.write_text(patch(path.read_text()))
    subprocess.run(["cargo", "build", "--release", "--locked", "--example", "stage74",
                    "--target-dir", out, "-j", "4"], cwd=work, check=True)
    info = dict(original=manifest["binary"], probe=digest(path),
                measured=digest(out/"release/examples/stage74"))
    (out/"timing.json").write_text(json.dumps(info, sort_keys=True)+"\n")
    print(info)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--original", type=Path, required=True)
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    build(args.original, args.out)
