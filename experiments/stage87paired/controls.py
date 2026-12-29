"""Use the same static program for changed parameters, bindings and peak controls."""
import argparse
import gzip
import json
from pathlib import Path
import signal
from tempfile import TemporaryDirectory

from ..stage72 import encode, require
from ..stage74 import digest, encoded
from ..stage83legacy import read
from ..stage87cold import arguments, bindings, edges
from ..stage87cold.report import SECOND
from ..stage87counter.__main__ import child
from ..stage87mixed.__main__ import LABELS
from . import HERE
from .identity import tools


def gap_requests():
    yield "first", edges.SIM
    for missing in ("a.cells", "b.cells", "both"):
        remaining = {k: v for k, v in edges.BASE["libraries"].items()
                     if missing not in (k, "both")}
        yield missing, dict(edges.SIM, libraries=remaining)
        yield "recover-" + missing, edges.SIM


def collect_gaps(programs):
    with TemporaryDirectory() as work:
        folder = Path(work)
        edges.write(folder, edges.FILES)
        sequences = []
        for binary in programs.values():
            replies = []
            with child(folder, binary, 1) as proc:
                for name, req in gap_requests():
                    raw = encoded(req)
                    proc.stdin.write(raw)
                    proc.stdin.flush()
                    replies.append(dict(name=name, request=edges.sha(raw),
                                        response=proc.stdout.readline().decode()))
            sequences.append(replies)
        require(sequences[0] == sequences[1], "binding omissions changed replies")
    return sequences[0]


def verify_gaps(rows, controls):
    first = controls["suites"]["direct"][0]["hot"]
    repeated = controls["suites"]["direct"][1]["hot"]
    for data, (name, req) in zip(rows, gap_requests(), strict=True):
        require(data["name"] == name and data["request"] == edges.sha(encoded(req)),
                "missing binding input")
        if name == "first" or name.startswith("recover-"):
            key = first if name == "first" else repeated
            require(data["response"] == controls["replies"][key], "incorrect binding recovery")
        else:
            response = json.loads(data["response"])
            require(response.get("ok") is False and "trace" not in response
                    and "diagnostic" in response, "accepted missing key")
            d = response["diagnostic"]
            expected = "b.cells" if name == "b.cells" else "a.cells"
            require(d["code"] == "E_IMPORT"
                    and expected in d["message"] and d["primary"]["file"] == "Cross.xdl"
                    and d["primary"]["line"] == (2 if expected == "b.cells" else 1),
                    "missing key must fail at its import")


def collect(programs, *, expected_tools=None):
    expected = tools() if expected_tools is None else expected_tools
    require({k: digest(p) for k, p in programs.items()} == expected, "wrong compiler")
    signal.signal(signal.SIGALRM, edges.timeout)
    pair = dict(rc2=programs["base"], candidate=programs["fast"])
    result = edges.collect(pair)
    result.update(source=arguments.SOURCE, requests=list(arguments.requests()),
                  arguments=arguments.run(pair))
    missing = collect_gaps(pair)
    memory = bindings.collect_programs({k: programs[k] for k in LABELS}, expected_tools=expected)
    require({k: digest(p) for k, p in programs.items()} == expected, "compiler changed")
    return dict(controls=result, missing=missing, memory=memory)


def review(data, *, expected_tools=None):
    expected = tools() if expected_tools is None else expected_tools
    controls = data["controls"]
    arguments.verify(controls, expected_tools=expected)
    prior = read(SECOND / "edges.json.gz")
    require(all(prior[k] == controls[k] for k in ("source", "arguments", "requests")),
            "argument controls changed")
    verify_gaps(data["missing"], controls)
    summary = bindings.review(data["memory"], expected_tools=expected)
    summary["risks"] = [[size, key] for size, rows in summary["points"].items()
                        for key, item in rows.items() if item["risk"]]
    return summary


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("archive", type=Path, nargs="?", default=HERE / "controls.json.gz")
    cli.add_argument("--programs", type=Path, nargs=4, metavar=("A", "R", "B", "LLVM"))
    args = cli.parse_args()
    if args.programs:
        programs = dict(zip(("base", "repeat", "fast", "llvm"),
                            (p.resolve() for p in args.programs), strict=True))
        with args.archive.open("xb") as stream:
            stream.write(gzip.compress(encoded(collect(programs)), mtime=0))
    print(encode(review(read(args.archive))).decode(), end="")
