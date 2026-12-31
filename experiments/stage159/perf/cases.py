"""Fixed review inputs, expected outcomes and one-shot CLI checks."""
import argparse
from dataclasses import dataclass
import json
from pathlib import Path
from random import Random
from shutil import copy, copytree
import subprocess
from tempfile import TemporaryDirectory

from experiments.stage141events.__main__ import require
from experiments.stage153.control import oracle
from experiments.stage156hold.oracle import HERE, rows, sources
from experiments.stage156hold.review import final

# Full revision B is behaviorally equal to A but changes the expression under review.
# A fault followed by B must rerun all checks. Undo withdraws the overlays.
@dataclass
class Case:
    work: Path
    task: str
    design: dict
    focus: str
    tests: list[str]
    first_error: tuple
    bits: int
    changes: dict

    def prepare(self):
        for phase, files in self.changes.items():
            (self.work/phase).mkdir()
            for name, text in files.items():
                (self.work/phase/name).write_text(text)

    def cli(self, phase):
        args = ["assist", self.design["top"]]
        for path in self.design["libs"]:
            args.extend(["--lib", path])
        for key, val in self.design["params"].items():
            args.extend(["-P", f"{key}={val}"])
        args.extend(["--review", "review.json", "--path", self.focus, "--limit", "64"])
        if phase != "base":
            args.extend(["--baseline", "base.json"])
        for path in self.changes.get(phase, {}):
            args.extend(["--replace", f"{path}={phase}/{path}"])
        if phase == "repair":
            args.append("--full")
        return args

    def verify(self, phase, report):
        r = report["review"]
        if phase in ("base", "undo"):
            require(r["status"] == "context" and r["tests"] == self.tests, phase)
            return
        fault = phase == "fault"
        require(r["status"] == ("rejected" if fault else "checked"), (phase, r["status"]))
        names = self.tests if phase == "repair" else self.tests[:1 if self.task == "control" else 2]
        require(r["selection"]["selected"] == names and set(r["tests"]) == set(names),
                (self.task, phase, r["selection"]))
        require(r["diff"]["new"]["metrics"]["register_bits"] == self.bits, self.task)
        require(not r["budget"]["violations"], r["budget"])
        wiring = "not_requested" if self.task == "control" else "matched"
        require(r["wiring"]["status"] == wiring, r["wiring"])
        for result in r["tests"].values():
            if fault:
                event = result["diagnostic"]["event"]
                require(tuple(event[key] for key in ("index", "phase", "signal", "expected", "actual"))
                        == self.first_error, event)
            else:
                require(result["checked"] == (260 if self.task == "control" else 6), result)


def small(root, task):
    work = copytree(HERE/task, root/task)
    top, *libs = sources(task)
    a = {p.name: p.read_text() for p in sorted(final(task, "review").glob("*.xum"))}
    if task == "press":
        w, focus, bits, tests = 4, "yr", 17, ["right", "peers"]
        first_error = (3, "after", "yd", 4, 2)
        fault = a | {"press.xum": a["press.xum"].replace("en = ed", "en = er")}
        leaf, old, new = "press_lane.xum", "en ? d : sample", "!en ? sample : d"
    else:
        w, focus, bits, tests = 5, "wire_a", 14, ["bus", "decoded", "bypass"]
        first_error = (2, "after", "left", 2, 1)
        fault = {"frame.xum": a["frame.xum"]}
        leaf, old, new = "frame.xum", "take ? item : saved", "!take ? saved : item"
    actual = [json.loads(line) for line in (work/"public.jsonl").read_text().splitlines()]
    require(actual == rows(task, w, public=True), task)
    b = a | {leaf: a[leaf].replace(old, new)}
    require(a != b and a != fault, task)
    return Case(work, task, dict(version=1, top=top, libs=libs, params={}), focus, tests,
                first_error, bits, dict(edit=a, alternate=b, fault=fault, repair=b))


def control(root):
    work = root/"control"
    work.mkdir()
    files = ["control.xum", "head_counter.xum", "grant.xum", "bucket.xum"]
    for name in files:
        copy(Path(oracle.__file__).parent/name, work/name)
    tests = ["value", "owner", "ack", "fault"]
    cases = []
    try:
        for j, key in enumerate(tests):
            # Keep the fixed prefix and use independent tails as in the original audit.
            oracle.Random = lambda seed: Random(seed + j)
            data, _ = oracle.oracle(98)
            require(len(data) >= 260, key)
            path = key + ".jsonl"
            (work/path).write_text(oracle.text(data[:260]))
            cases.append(dict(name=key, outputs=[key], sim=path))
    finally:
        oracle.Random = Random
    (work/"review.json").write_text(json.dumps(dict(tests=cases)))
    path = work/"bucket.xum"
    src = path.read_text()
    add = "count +% step_in"
    require(src.count(add) == 1, add)
    path.write_text(src.replace(add, "count -% step_in"))
    a = {path.name: src}
    b = {path.name: src.replace(add, "step_in +% count")}
    fault = {path.name: src.replace(add, "count +% (step_in +% 1)")}
    design = dict(version=1, top=files[0], libs=files[1:], params=dict(N=98))
    return Case(work, "control", design, "value", tests, (5, "after", "value", 9, 10), 393,
                dict(edit=a, alternate=b, fault=fault, repair=b))


def fixtures(root, exe):
    for case in (small(root, "press"), small(root, "hub"), control(root)):
        case.prepare()
        reports = {}
        for phase in ("base", *case.changes, "undo"):
            out = subprocess.run([exe, *case.cli(phase)], cwd=case.work, timeout=60,
                                 capture_output=True)
            require(out.returncode == int(phase == "fault") and not out.stderr, out.stdout[:512])
            result = json.loads(out.stdout)
            case.verify(phase, result)
            if phase == "base":
                (case.work/"base.json").write_bytes(out.stdout)
            else:
                require(result["snapshot"] == reports["base"]["snapshot"], phase)
            reports[phase] = result
        require(reports["base"] == reports["undo"], case.task)
        yield case, reports


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("xumi", type=Path)
    args = p.parse_args()
    with TemporaryDirectory() as tmp:
        for design, checks in fixtures(Path(tmp), args.xumi.resolve(strict=True)):
            print(design.task, design.bits, design.first_error, checks["edit"]["review"]["selection"])
