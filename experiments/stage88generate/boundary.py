"""Compare ordinary CLI generation with both JSON sessions and a large single RAM."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from ..stage74.report import require
from ..stage88release.prepare import save, stamp
from . import HERE
from .build import binary, identity


def run(exe, folder, *args, data=b""):
    p = subprocess.run([exe, *args], cwd=folder, input=data, capture_output=True, check=True, timeout=60)
    require(not p.stderr, p.stderr)
    return p.stdout


def sessions(programs, folder, name):
    requests = [dict(emit="netmap", no_source_comments=flag) for flag in (False, True, False)]
    manifests = [dict(row, top=name, version=1, emit=["netmap"]) for row in requests]

    def answers(messages, *args):
        data = b"".join(json.dumps(req).encode() + b"\n" for req in messages)
        a, b = [run(exe, folder, *args, data=data) for exe in programs]
        require(a == b and len(a.splitlines()) == 3, "changed reply bytes")
        rows = [json.loads(line) for line in a.splitlines()]
        require(all(row["ok"] is True for row in rows), "rejected request")
        return rows, sha256(a).hexdigest()

    old, first = answers(requests, name, "--session")
    v1, second = answers(manifests, "--session-v1")
    outputs = []
    for i, req in enumerate(requests):
        extra = ["--no-source-comments"] if req["no_source_comments"] else []
        a, b = [run(exe, folder, name, "--emit", "netmap", *extra) for exe in programs]
        require(a == b and json.loads(a) == old[i]["netmap"] == v1[i]["artifacts"]["netmap"],
                "CLI output differs from session")
        outputs.append(sha256(a).hexdigest())
    require(outputs[0] == outputs[2] != outputs[1], "comments not toggled")
    return dict(session=first, v1=second, cli=outputs)


def large(programs, folder, name):
    rows = {}
    for exe in programs:
        args = [name, "-P", "W=32", "-P", "D=1024"]
        target = folder / "netmap"
        target.unlink(missing_ok=True)
        require(not run(exe, folder, *args, "--emit", "netmap", "-o", "netmap"), "unexpected output")
        info = stamp(target)
        require(rows.setdefault("artifact", info) == info, "large RAM differs")
        answer = run(exe, folder, *args, "--verify-map", "netmap")
        require(json.loads(answer) == dict(ok=True, top="Ram", verified=["map"])
                and rows.setdefault("reply", answer.decode()) == answer.decode(), "wrong receipt")
    return rows


def collect(root):
    receipt = identity(root)
    programs = [binary(root, k) for k in "AB"]
    with TemporaryDirectory() as tmp:
        folder = Path(tmp)
        name = '片"\\组.xdl'
        source = HERE.parents[1] / "examples/storage/ram.xdl"
        (folder / name).write_bytes(source.read_bytes())
        results = dict(programs=receipt["programs"], source=stamp(source),
                       sessions=sessions(programs, folder, name), single=large(programs, folder, name))
    require(identity(root) == receipt, "wrong program")
    save(root / "boundary.json.gz", results)
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    collect(cli.parse_args().root.resolve())
