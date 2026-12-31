"""Check the compact verifier against the 88d controls and recompute the peak decisions."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

from ..evidence import read_json
from ..stage72 import encode
from ..stage74 import digest
from ..stage74.report import require
from ..stage82delivery import read
from ..stage88generate.review import peaks as grouped, validate as freeze
from ..stage88stream.ram import ram_source
from . import HERE, PROGRAMS, SOURCES, PATCH
from .probe import MODES
from .rows import cases

ARCHIVE = "a840021060ab4446e648f6a145a76d4838f7f3811fb14ab97b572083cf133ae9"


def validate(data):
    old = read_json(ARCHIVE, "experiments/stage88generate/results/controls.json.gz")
    freeze(old)
    old["build"].update(programs=PROGRAMS, sources=SOURCES, compact=digest(PATCH))
    old["edges"]["programs"] = list(PROGRAMS.values())
    require(encode(data) == encode(old), "changed inputs, output, programs or first error")


def original_controls():
    controls = read_json(ARCHIVE, "experiments/stage88verify/results/controls.json.gz")
    validate(controls)
    return controls


def original_seed():
    return read_json(ARCHIVE, "experiments/stage88verify/results/seed.json.gz")


def peaks(rss, token):
    # Same command validation and grouping. The 20% improvement criterion
    # applies to delivery and the three verifier cases, not to generation.
    report = grouped(rss, token)
    stops = []
    for name, values in report["peak_kib"].items():
        _, mapping, phase = name.split("/")
        if phase == "emit":  # same command as phase == mapping
            continue
        if 10 * values["B"] > 11 * max(values["A"], values["R"]):
            stops.append(name + " regression")
        if mapping == "netmap" and phase in ("delivery", "verify", "reordered", "tables"):
            if 5 * values["B"] > 4 * min(values["A"], values["R"]):
                stops.append(name + " target")
    report["stops"] = stops
    return report


PROBES = {
    "A": ("87e6aa975e9cd51e7abcd2fc430a60dd0479096f83f0d858212694698c7e0fec",
          "93013510e7c8d3fa95e087f9ff0c05cfefd2ccd569703d7af12e1f786c7da750"),
    "B": ("0c1873818c8536b86f5cc0859f882bb3af561f4dd57c43a9485d3c166d17002e",
          "6f6f6b1d0fa9cfc8c2028fbe187cc37c66751e9412426bbfa5e8a6ca7074fd23"),
}
ROW_DIGEST = "ed5e6eb11724df8c9cf64030aaab4ce89848392a37b13b3bcf44ad7b7a79bf3b"


def rows(report, tree):
    require(report["programs"] == PROGRAMS, "wrong row programs")
    require(report["source"] == sha256(ram_source()).hexdigest(), "wrong RAM source")
    canonical = json.dumps(tree, ensure_ascii=False, indent=2) + "\n"
    require(sha256(canonical.encode()).hexdigest() == report["map"], "changed RAM map")
    records = report["rows"]
    require(len(records) == 91, "missing shape")
    ok = 0
    for label, raw, expected in cases(tree):
        item = records[label]
        require(item["input"] == sha256(raw.encode()).hexdigest()
                and expected == item["expected"], "changed row test")
        code, out, err = item["reply"]
        if expected is None:
            require(code == 0 and not err and json.loads(out) ==
                    dict(ok=True, top="Ram", verified=["map"]), "valid map rejected")
            ok += 1
        else:
            require(code == 1 and not out and expected in err, "wrong first error")
    require(sha256(encode(report)).hexdigest() == ROW_DIGEST, "changed offset or verdict")
    return dict(valid=ok, invalid=len(records)-ok)


def probes(raw, systems):
    require(raw.keys() == PROGRAMS.keys(), "missing probes")
    generated = read_json(ARCHIVE, "experiments/stage88generate/results/probe.json.gz")["A"]["cases"]
    expected = {f"{name}/{mode}" for name in systems for mode in MODES}
    result = {}
    for role, data in raw.items():
        require((data["source"], data["program"]) == PROBES[role]
                and data["cases"].keys() == expected, "wrong probe program or inputs")
        for label, case in data["cases"].items():
            name, mode = label.split("/")
            reply = systems[name]["replies"]["netmap"][mode]
            require(case["reply"] == reply, "changed probe output")
            seq = case["samples"]
            order = ["built", "read", "syntax", "decoded", "released"]
            order.extend(s[0] for s in generated[name]["samples"][:-1])
            order.append("compare")
            if mode != "tables":
                order.extend(["accepted", "file/gates", "file/rtlil", "file/sv", "file/v"])
            require([s[0] for s in seq] == order, "phase order or missing coverage")
            require(all(type(v) is int and type(h) is int and h >= v > 0 for _, v, h in seq),
                    "invalid probe reading")
            result[label + "/" + role] = dict(
                samples=len(seq), maximum=max(seq, key=lambda row: row[1])[0],
                rss={k: v for k, v, _ in seq if "/" not in k},
                hwm_reversals=sum(a[2] > b[2] for a, b in zip(seq, seq[1:])),
            )
    return result


def inspect(root):
    path = root / "controls.json.gz"
    data = read(path)
    validate(data)
    shapes = rows(read(root / "rows.json.gz"), read(root / "seed.json.gz"))
    samples = probes(read(root / "probe.json.gz"), data["systems"])
    series = root / "series"
    summary = peaks(read(series / "rss.json.gz"), digest(path))
    require(encode(summary) == encode(read(series / "peaks.json.gz")), "stale peak summary")
    return dict(shapes=shapes, probe=samples, **summary)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path, nargs="?", default=HERE / "results")
    args = cli.parse_args()
    print(json.dumps(inspect(args.root), indent=2))
