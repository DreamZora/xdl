"""Replay all recorded requests and an explicit same-address discriminator at the RAM bank."""
import argparse
import json
from pathlib import Path
import re

from ..n5.overlay import NOTICE, one
from .analyze import pairs
from .system import HERE, MODELS, MODULE, RAM, digest, invoke

SHORT = [(0, 0, 1, 0, 31), (0, 0, 1, 1, 52), (1, 0, 0, 0, 0), (1, 1, 0, 0, 0),
         (1, 0, 0, 0, 0), (1, 1, 1, 1, 78), (1, 1, 0, 0, 0)]


def model(root, name, xumi):
    if name == "xumi":
        return ["-DXumi", xumi]
    if name == "fpga":
        return ["-DFPGA", MODELS / "fpga/model" / MODULE]
    if name in ("collapsed", "no-pulse", "no-1ps", "no-10ps"):
        text, count = re.subn(r"assign #(?:1|0\.1) ", "assign ", RAM.read_text())
        if count != 11:
            raise ValueError("unexpected delay sites")
        if name != "collapsed":
            text = RAM.read_text()
            if name in ("no-pulse", "no-10ps"):
                text = one(text, "assign #1 reclk_d1", "assign reclk_d1")
            if name in ("no-pulse", "no-1ps"):
                text = one(text, "assign #0.1 r0_clk_d0p1", "assign r0_clk_d0p1")
        path = root / RAM.name
        path.write_text(NOTICE + text)
        return [path]
    return [RAM]


def build(root, engine, name, xumi, jobs):
    bench = ["-DSYNTHESIS", HERE / "bench.sv", *model(root, name, xumi)]
    if engine == "icarus":
        invoke(root, ["iverilog", "-g2012", "-s", "bench", "-o", "sim", *bench], root, "build.log")
        return ["vvp", root / "sim"]
    timing = ["--timing", "-CFLAGS", "-DSTEP_DELAYS"] if engine == "timed" else ["--no-timing"]
    invoke(root, ["verilator", "--cc", "--exe", "--build", "--top", "bench", "-j", str(jobs),
                  "-Wno-fatal", "-DMANUAL", *timing, HERE / "clock.cpp", *bench], root, "build.log")
    return [root / "obj_dir/Vbench"]


def stimuli(root, requests):
    with (root / "requests.hex").open("w") as out:
        for re_, ra, we, wa, wd in requests:
            print(f"{re_<<281|ra<<277|we<<276|wa<<272|wd:071x}", file=out)


def run(root, program, name, requests):
    folder = root / name
    folder.mkdir()
    stimuli(folder, requests)
    invoke(folder, [*program, f"+count={len(requests)}"], folder, "sim.log", timeout=900)
    result = {}
    with (folder / "sim.log").open() as source:
        for line in source:
            if not line.startswith("READ "):
                continue
            _, index, raw = line.split()
            if int(index) in result or len(raw) != 68:
                raise ValueError(f"invalid read {index}")
            result[int(index)] = "x" if raw == "x"*68 else int(raw, 16)
    if list(result) != [i for i, row in enumerate(requests) if row[0]]:
        raise ValueError("read sequence changed")
    return result


def workload(trace):
    requests, expected, actual = [], {}, {}
    array = [None]*16
    for _, p, n in pairs(trace):
        re_, ra, we, wa, wd = p[:5]
        if p[5]:
            actual[len(requests)-1] = n[7]
        if re_:
            if array[ra] is None or we and ra == wa:
                raise ValueError("unexpected collision or missing write")
            expected[len(requests)] = array[ra]
        if we:
            array[wa] = wd
        requests.append(p[:5])
    if len(requests) != 78660 or len(expected) != 58464 or expected.keys() != actual.keys():
        raise ValueError("incomplete trace")
    return requests, expected, actual


def replay(root, path, engine, name, jobs):
    root.mkdir(parents=True)
    command = build(root, engine, name, path / "migration/N5Partial.sv", jobs)
    short = list(run(root, command, "short", SHORT).values())
    requests, expected, actual = workload(path / "default/trace.log")
    output = run(root, command, "full", requests)
    errors = sum(expected[k] != value for k, value in output.items())
    mismatch = sum(actual[k] != value for k, value in output.items())
    report = dict(short=short, read_errors=errors, different_from_default=mismatch, reads=len(output),
                  requests=len(requests), inputs=digest(root / "full/requests.hex"))
    print(root.name, report, flush=True)
    (root / "results.json").write_text(json.dumps(report, indent=2) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--jobs", type=int, choices=range(1, 7), default=4)
    parser.add_argument("engine", choices=["icarus", "timed", "notiming"])
    parser.add_argument("model", choices=["bank", "collapsed", "no-pulse", "no-1ps", "no-10ps", "fpga", "xumi"])
    args = parser.parse_args()
    path = args.root.resolve()
    replay(path / f"{args.engine}-{args.model}", path, args.engine, args.model, args.jobs)


if __name__ == "__main__":
    main()
