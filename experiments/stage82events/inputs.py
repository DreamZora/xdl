"""Independent expectations for the three designs, with paired first-error controls."""
import json
from pathlib import Path

from ..holdout import recorded
from ..stage74 import digest
from ..stage74.report import require
from ..stage74systems import _materialize, _project
from ..stage82capture.reference import replay, stimulus
from . import HERE

LENGTHS = dict(short=2048, full=24001, capture=2544, pipeline=16384)
CAPTURE = HERE.parent/"stage82capture"
PIPE = HERE.parents[1]/"examples/async_hierarchy"


def pipeline():
    previous, first, second, tail = 0, 0, 0, 3
    for n in range(LENGTHS["pipeline"]):
        clk = (n//2+n//17) & 1
        reset = n % 197 < 2
        run = int(n % 11 < 7)
        value = (n*3+n//5) % 4
        if reset:
            first, second, tail = 0, 0, 3
        elif not previous and clk and run:
            first, second, tail = value, first, second
        previous = clk
        yield dict(inputs=dict(clk=clk, rst_n=int(not reset), run=run, data_in=value),
                   expect=dict(first=first, second=second, data_out=tail))


def rows(directory, name):
    if name in ("short", "full"):
        command, samples = _materialize("r8", directory)
        project = _project(Path("."), command)
        require(not project.pop("params"), "unexpected parameters")
        data = [dict(inputs=p, expect=q) for p, q, _ in samples]
        require(len(data) == LENGTHS["full"], "changed R8")
        return project, data[:LENGTHS[name]]
    if name == "capture":
        root, top, libs = CAPTURE/"modified", "Capture.xdl", ["Stamp.xdl", "Ledger.xdl"]
        pins = stimulus()
        data = [dict(inputs=p, expect=q) for p, q in zip(pins, replay(pins, True)[0], strict=True)]
    else:
        root, top, libs = PIPE, "Pipeline.xdl", ["Stage.xdl"]
        data = list(pipeline())
    for file in [top, *libs]:
        (directory/file).write_bytes(recorded(root/file))
    return dict(top=top, libs=libs, images={}), data


def encode(items):
    return "".join(json.dumps(row, sort_keys=True, separators=(",", ":"))+"\n" for row in items)


def prepare(work):
    cases = {}
    for name, length in LENGTHS.items():
        folder = work/name
        folder.mkdir()
        case, items = rows(folder, name)
        require(len(items) == length, "event count")
        (folder/"case.json").write_text(json.dumps(case, sort_keys=True))
        (folder/"good").write_text(encode(items))
        if name == "capture":
            seal = json.loads((CAPTURE/"seal.json").read_bytes())
            require(digest(folder/"good") == seal["files"]["modified.jsonl"], "changed Capture")
        ports = sorted(items[0]["expect"])
        require(all(sorted(row["expect"]) == ports for row in items), "port coverage")
        clocks = {"clk", "sys_clk", "io_clk", "sample_clk", "log_clk"}
        pins = items[0]["inputs"].keys()-clocks
        stable = sum(all(a["inputs"][k] == b["inputs"][k] for k in pins)
                     for a, b in zip(items, items[1:]))
        index, pin = (length-1)//2, ports[0]
        actual = items[index]["expect"][pin]
        items[index]["expect"][pin] ^= 1
        items[-1]["expect"][pin] ^= 1
        (folder/"bad").write_text(encode(items))
        fault = f'Error: "event {index+1} {pin} expected={actual^1} actual={actual}"\n'
        files = ["case.json", case["top"], *case["libs"], *case["images"].values(), "good", "bad"]
        cases[name] = dict(files={f: digest(folder/f) for f in files}, fault=fault, outputs=ports,
                           events=length, stable_inputs=stable, bytes=(folder/"good").stat().st_size)
    return cases
