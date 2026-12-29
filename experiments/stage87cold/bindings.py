"""Peak cost of large exact binding lists that the design never imports."""
import argparse
from pathlib import Path
from tempfile import TemporaryDirectory

from ..stage72 import encode, require
from ..stage74 import digest, encoded
from ..stage83legacy import read
from ..stage87counter.__main__ import child
from ..stage87mixed import fields, fixture, sha
from ..stage87mixed.__main__ import LABELS
from ..stage87mixed.report import guard
from . import HERE
from .report import tools

SIZES = (0, 64, 1024, 8192, 32768)


def schedule():
    for size in SIZES:
        for i in range(3):
            for label in LABELS[i:] + LABELS[:i]:
                yield size, i, label


def steps(case, size):
    def keys(prefix):
        return {f"{prefix}.cell{i}": f"{prefix}/cell{i}/index.xdl" for i in range(size)}

    first = case.request(libraries=keys("original"))
    yield "source", first, fields(case, build=True)
    yield "same", first, fields(case)
    yield "swap", case.request(libraries=keys("changed")), fields(case)
    yield "drop", case.request(), fields(case)
    yield "sim", case.request(case.file(2)), case.gold[2, "interpreter", False]


def collect(build, base, record=HERE):
    programs = dict(base=base, fast=build / "fast", repeat=build / "original")
    return collect_programs(programs, expected_tools=tools(record))


def collect_programs(programs, *, expected_tools):
    identity = {k: digest(v) for k, v in programs.items()}
    require(identity == {k: expected_tools[k] for k in LABELS}, "programs")
    data = dict(tools=identity, samples=[])
    with TemporaryDirectory() as temp:
        folder = Path(temp)
        case = fixture("pipe", folder)
        for size, i, label in schedule():
            measures = {}
            with child(folder, programs[label], 0) as proc:
                for key, req, expected in steps(case, size):
                    proc.stdin.write(req)
                    proc.stdin.flush()
                    got = proc.stdout.readline()
                    require(got == expected, f"reply {label} {size} {key}")
                    lines = Path(f"/proc/{proc.pid}/status").read_text().splitlines()
                    peak = next(int(s.split()[1]) for s in lines if s.startswith("VmHWM:"))
                    measures[key] = dict(peak_kib=peak, size=len(req), req=sha(req), reply=sha(got))
            data["samples"].append(dict(size=size, run=i, label=label, measures=measures))
    require(identity == {k: digest(v) for k, v in programs.items()}, "programs changed")
    return data


def review(data, record=HERE, *, expected_tools=None):
    if expected_tools is None:
        expected_tools = tools(record)
    require(data["tools"] == {k: expected_tools[k] for k in LABELS}, "programs")
    case = fixture("pipe")
    inputs = {size: {k: dict(size=len(req), req=sha(req), reply=sha(reply))
                     for k, req, reply in steps(case, size)} for size in SIZES}
    peaks = {}
    decreases = []
    for row, (size, i, label) in zip(data["samples"], schedule(), strict=True):
        require((row["size"], row["run"], row["label"]) == (size, i, label), "sample order")
        observations = row["measures"]
        require(observations.keys() == inputs[size].keys(), "missing build")
        prev = 1
        for key, gold in inputs[size].items():
            observed = observations[key]
            peak = observed["peak_kib"]
            require(observed == dict(gold, peak_kib=peak), "reply or binding list")
            require(type(peak) is int and peak > 0, "missing VmHWM")
            # Preserve raw /proc readings. A fall does not erase any earlier peak.
            if peak < prev:
                decreases.append([size, i, label, key, prev, peak])
            prev = peak
            group = peaks.setdefault(str(size), {}).setdefault(key, {})
            group[label] = max(peak, group.get(label, 0))
    points = {size: {key: dict(kib=values, **guard(values)) for key, values in cases.items()}
              for size, cases in peaks.items()}
    return dict(decreases=decreases, points=points)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("file", type=Path, nargs="?")
    cli.add_argument("--build", type=Path)
    cli.add_argument("--base", type=Path)
    cli.add_argument("--bounded", action="store_true")
    args = cli.parse_args()
    variant = HERE / "bounded" if args.bounded else HERE
    args.file = args.file or variant / "bindings.json"
    if args.build and args.base:
        with args.file.open("xb") as stream:
            stream.write(encode(collect(args.build.resolve(), args.base.resolve(), variant)))
    elif args.build or args.base:
        cli.error("need both --base and --build")
    print(encode(review(read(args.file), variant)).decode(), end="")
