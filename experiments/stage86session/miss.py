"""Observe extra work on a cache miss, separately from the timed binaries."""
import argparse
import gzip
import json
import os
from pathlib import Path
import signal
from shutil import copytree, copy2
from statistics import median
from tempfile import TemporaryDirectory

from xumi_tools.coverage import require
from xumi_tools.project import digest, encoded
from ..stage74edits.measure import finish, launch, timeout
from ..stage74probe import replace_once
from ..stage86edits import Design, STEPS, SYSTEMS, sha
from ..stage86edits.measure import exchange, populate, save
from ..stage86phases.build import binary
from ..stage86reuse import CPUS, ROUNDS
from ..stage88generate.build import compile_tree
from . import HERE
from .build import confirm


def instrument(text):
    text = replace_once(text, "let old = self.previous.as_ref();", """let old = self.previous.as_ref();
        let watch = Instant::now();
        let mut visited = 0;""")
    text = replace_once(text, "&& b.source_files()", "&& b.source_files().inspect(|_| visited += 1)")
    text = replace_once(text, "let mut result = hit.clone();", """let ns = watch.elapsed().as_nanos();
            eprintln!("hit {ns} {visited} 0 0");
            let mut result = hit.clone();""")
    text = replace_once(text, "let mut next = Build {", """let ns = watch.elapsed().as_nanos();
        let mut next = Build {""")
    text = replace_once(text, "prior: &self.cones,", "transfer: 0, prior: &self.cones,")
    text = replace_once(text, "prior: &'a connections::Summaries,", "transfer: u128, prior: &'a connections::Summaries,")
    text = replace_once(text, "if !self.stack.is_empty() || old.top", """let import = Instant::now();
        if !self.stack.is_empty() || old.top""")
    text = replace_once(text, "        true\n    }\n\n    fn enter(", """        self.transfer += import.elapsed().as_nanos();
        true
    }

    fn enter(""")
    return replace_once(text, "walk.run(params)?;", """let built = walk.run(params);
        let count = walk.cones.len();
        eprintln!("miss {ns} {visited} {count} {}", walk.transfer);
        built?;""")


def replay(folder, exe, name):
    design = Design(name)
    populate(folder, design)
    entries = []
    with launch(exe, folder) as proc:
        for step in ["initial", *(STEPS * ROUNDS)]:
            save(folder, design, step)
            raw = exchange(proc, design.payloads[step])
            design.validate(raw, step, "hot")
            signal.alarm(15)
            try:
                mode, *values = proc.stderr.readline().decode().split()
            finally:
                signal.alarm(0)
            entries.append([step, sha(raw), mode, *map(int, values)])
        finish(proc, True)
    return entries


def collect(tree, folder):
    confirm(tree)
    folder.mkdir(parents=True)
    for name in ("Cargo.toml", "Cargo.lock", "build.rs"):
        copy2(tree / name, folder / name)
    for name in ("src", "examples"):
        copytree(tree / name, folder / name)
    code = folder / "src/project.rs"
    code.write_text(instrument(code.read_text()))
    compile_tree(folder)
    exe = binary(folder)
    result = dict(source=digest(code), probe=digest(exe), baseline=digest(binary(tree)), windows={})
    prior = signal.signal(signal.SIGALRM, timeout)
    mask = os.sched_getaffinity(0)
    try:
        for cpu in CPUS:
            os.sched_setaffinity(0, {cpu})
            with TemporaryDirectory() as tmp:
                result["windows"][str(cpu)] = {k: replay(Path(tmp) / k, exe, k) for k in SYSTEMS}
    finally:
        os.sched_setaffinity(0, mask)
        signal.signal(signal.SIGALRM, prior)
    require(digest(exe) == result["probe"], "probe changed")
    return result


def verify(data):
    build = json.loads((HERE / "build.json").read_bytes())
    require(data["baseline"] == build["compiler"] and
            data["probe"] == "875b041191ddd165a6f3020c9b4afa1bdeafe87ee775d37e937e4e5f4a2b9e13" and
            data["source"] == "5f7b4922f79c982bb4d850602a9a0f05be0b904a3c599edd1f390dfa6b5e40c3",
            "wrong probe")
    require(set(data["windows"]) == set(map(str, CPUS)), "missing cpu")
    for cpu, systems in data["windows"].items():
        old = json.loads(gzip.decompress((HERE / f"results/cpu{cpu}.json.gz").read_bytes()))
        require(systems.keys() == SYSTEMS.keys(), "incomplete systems")
        for name, rows in systems.items():
            expected = [r for r in old["systems"][name]["rows"] if r["label"] == "B"]
            for row, item in zip(rows, expected, strict=True):
                step, reply, mode, ns, visited, count, transfer = row
                hit = step in ("check", "sources", "repeat", "repair")
                require(step == item["step"] and reply == item["response"], "changed reply")
                require(mode == ("hit" if hit else "miss"), "wrong selection")
                require(all(type(v) is int and v >= 0 for v in (ns, visited, count, transfer)),
                        "invalid counters")
                if hit:
                    require(visited > 0 and count == transfer == 0, "hit reentered walk")
                if step == "error":
                    require((visited, count) == {"r6c": (9, 1), "n4b": (17, 2)}[name],
                            "unexpected error work")
            errors = [r for r in rows if r[0] == "error"]
            require(len(errors) == ROUNDS, "wrong coverage")
            yield cpu, name, [median(r[i] for r in errors) for i in range(3, 7)]


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--work", type=Path)
    cli.add_argument("--out", type=Path)
    args = cli.parse_args()
    if args.work and args.out:
        folder = args.out.resolve()
        require((HERE.parents[1] / "target").resolve() in folder.parents, "use target/")
        data = collect(args.work.resolve(), folder)
        (folder / "miss.json.gz").write_bytes(gzip.compress(encoded(data), mtime=0))
    elif not args.work and not args.out:
        data = json.loads(gzip.decompress((HERE / "miss.json.gz").read_bytes()))
    else:
        cli.error("specify both --work and --out")
    for summary in verify(data):
        print(*summary)
