"""Count actual summary constructions in separate debug binaries without timing."""
import argparse
import gzip
import io
import json
import os
from pathlib import Path
import signal
import subprocess
import tarfile
from tempfile import TemporaryDirectory

from xumi_tools.coverage import require
from xumi_tools.project import digest
from ..stage72 import encode
from ..stage74edits.measure import finish, launch, timeout
from ..stage74probe import replace_once
from ..stage86edits import STEPS, SYSTEMS, Design, sha
from ..stage86edits.measure import exchange, populate, save
from ..stage86phases import COMMIT
from . import HERE, PATCH


def compile_probe(root, trial, patch=PATCH):
    root.mkdir()
    source = subprocess.check_output(["git", "archive", COMMIT, "Cargo.toml", "Cargo.lock",
                                      "build.rs", "src", "examples/*.rs"])
    with tarfile.open(fileobj=io.BytesIO(source)) as tar:
        tar.extractall(root, filter="data")
    if trial:
        subprocess.run(["patch", "--batch", "--fuzz=0", "-p1"], input=patch.read_bytes(), cwd=root, check=True)
        changed = json.loads(patch.with_name("build.json").read_bytes())["changed"]
        require(all(digest(root/k) == v for k, v in changed.items()), "wrong trial")
    graph = root/"src/project/connections.rs"
    marker = 'eprintln!("+{name}"); '
    if trial and "get_or_init" in graph.read_text():
        expr = "Graph::build(child, build).summary()"
        text = replace_once(graph.read_text(), expr, "{ " + marker + expr + " }")
    else:
        expr = "let summary = Graph::build(child, summaries).summary();"
        text = replace_once(graph.read_text(), expr, marker + expr)
    expr = "let graph = Graph::build(d,"
    graph.write_text(replace_once(text, expr, 'eprintln!("?{path}"); ' + expr))
    session = root/"src/session/v1.rs"
    session.write_text(replace_once(session.read_text(), "out.flush()?;", 'out.flush()?; eprintln!(".");'))
    env = dict(os.environ, CARGO_TARGET_DIR=str(root/"target"))
    subprocess.run(["cargo", "build", "--offline", "--locked", "-j2", "--bin", "xdl"],
                   cwd=root, check=True, env=env)
    return root/"target/debug/xdl"


def record(binary, folder, design, repeat=False):
    populate(folder, design)
    rows = {}
    with launch(binary, folder) as proc:
        steps = ["initial", *STEPS] + (list(STEPS) if repeat else [])
        for i, step in enumerate(steps):
            save(folder, design, step)
            raw = exchange(proc, design.payloads[step])
            design.validate(raw, step, "hot")
            markers = []
            signal.alarm(15)
            try:
                while (line := proc.stderr.readline()) != b".\n":
                    require(line.startswith((b"+", b"?")), f"unexpected debug probe output: {line!r}")
                    markers.append(line.decode().strip())
            finally:
                signal.alarm(0)
            key = "again_" + step if i > len(STEPS) else step
            rows[key] = dict(response=sha(raw), markers=markers)
        finish(proc, True)
    return rows


def verify(data, patch=PATCH):
    ref = json.loads(gzip.decompress((HERE.parent/"stage86phases/first/samples.json.gz").read_bytes()))
    require(data["patch"] == digest(patch) and data["base"] == COMMIT, "wrong inputs")
    require(set(data["systems"]) == set(SYSTEMS), "missing design")
    for name, pair in data["systems"].items():
        system = ref["systems"][name]
        responses = {r["step"]: r["response"] for r in system["rows"]
                     if r["label"] == "rc2" and r["mode"] == "hot"}
        require(set(pair) == {"A", "B"} and all(set(arm) == set(responses) for arm in pair.values()),
                "incomplete experiment")
        for step, expected in responses.items():
            reply = json.loads(system["replies"][expected])
            a, b = pair["A"][step], pair["B"][step]
            require(a["response"] == b["response"] == expected, "wrong response")
            checks = [s for s in a["markers"] if s.startswith("?")]
            old = [s[1:] for s in a["markers"] if s.startswith("+")]
            rebuilt = set(reply.get("rebuilt", []))
            active = bool(rebuilt)
            children = (rebuilt | set(reply.get("reused", []))) - {reply.get("top")}
            require(len(old) == len(set(old)) and set(old) == (children if active else set()),
                    "unexpected baseline summary coverage")
            require(bool(checks) == active and (not active or checks[-1] == "?"+reply["top"]),
                    "missing parent check")
            require(b["markers"] == [s for s in a["markers"] if s in checks or s[1:] in rebuilt],
                    "wrong reuse or check sequence")


def run(binaries, patch=PATCH):
    output = dict(patch=digest(patch), base=COMMIT, systems={})
    prior = signal.signal(signal.SIGALRM, timeout)
    try:
        with TemporaryDirectory() as tmp:
            for name in SYSTEMS:
                design = Design(name)
                output["systems"][name] = {k: record(exe, Path(tmp)/(name+k), design)
                                           for k, exe in binaries.items()}
    finally:
        signal.signal(signal.SIGALRM, prior)
    verify(output, patch)
    return output


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("work", type=Path)
    folder = cli.parse_args().work.resolve()
    require((HERE.parents[1]/"target").resolve() in folder.parents, "need a new path under target/")
    folder.mkdir(parents=True)
    data = run({k: compile_probe(folder/k, k == "B") for k in "AB"})
    (folder/"counts.json").write_bytes(encode(data))
