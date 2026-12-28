"""Run a minimal pin and both cold input traces on six routed HX1K designs."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from shutil import copyfile

from ..stage11.flow import MANIFEST, resolve, tools
from ..stage33b.__main__ import digest, run
from ..stage39b.flow import simulate
from ..stage39b.shared import require, samples
from ..stage52ram import CASES, hash_text, vectors
from ..stage52ram.__main__ import references
from ..stage52ram.replay import compare
from . import CONTROL, HERE, ORIGINAL, probe


def base(depth):
    lines, inputs = [], []
    for step, (_, ports, before, after) in enumerate(samples(depth), 1):
        inputs.append(" ".join(f"{v:x}" for v in ports.values()))
        for phase, pair in (("P", before), ("S", after)):
            if pair:
                lines.append(f"{step} {phase} {pair['q']:016b} {pair['delayed']:016b}")
    lines.append(f"END {step}")
    return "\n".join(inputs)+"\n", "\n".join(lines)+"\n"


def difference(got, expected):
    actual, target = got.splitlines(), expected.splitlines()
    require(len(actual) == len(target) and actual[-1] == target[-1], "truncated or extra events")
    changed = 0
    first = last = None
    for a, b in zip(actual[:-1], target[:-1], strict=True):
        if a == b:
            continue
        require(a.split()[:2] == b.split()[:2], "different event order")
        event = dict(actual=a, expected=b)
        if first is None:
            first = event
        last = event
        changed += sum(x != y for x, y in zip(a, b, strict=True))
    return dict(sha256=hash_text(got), changed=changed, first=first, last=last)


def initial_window(got, expected):
    """For each delayed bit, verify exactly the samples before its first 1."""
    starts = [None]*16
    for actual, target in zip(got.splitlines(), expected.splitlines(), strict=True):
        if target.startswith("END "):
            require(actual == target and all(starts), "missing transitions")
            return starts
        a, b = actual.split(), target.split()
        require(a[:3] == b[:3] and len(a) == len(b) == 4, "wrong q, phase, or step")
        for bit, (pin, want) in enumerate(zip(a[3][::-1], b[3][::-1], strict=True)):
            if starts[bit] is None and want == "1":
                starts[bit] = int(b[0])
                require(b[1] == "S", "unexpected change before edge")
            if starts[bit] is None:
                require(pin == "x" and want == "0", "different initial pin state")
            else:
                require(pin == want, "unexpected error after first transition")
        if all(starts):
            # The remaining trace was already checked by difference() and
            # must have the exact byte hash of the archived raw simulation.
            return starts
    raise ValueError("unexpected end")


def prepare(work, parent, row):
    work.mkdir()
    for f in ("bench.sv", "stimulus.txt"):
        require(digest(parent/f) == row["sha256"][f], "different cold bench/input")
    require(digest(parent/"ram.bin") == row["chip"]["sha256"], "bitstream mismatch")
    copyfile(parent/"routed.json", work/"routed.json")
    run(work, "yosys", "-qp", "read_json routed.json; rename top Ram; write_verilog -noattr routed.v")
    require(digest(work/"routed.v") == digest(parent/"routed.v"), "different routed netlist")
    cells = json.loads((work/"routed.json").read_bytes())["modules"]["top"]["cells"]
    for name in ("q", "delayed"):
        for bit in range(16):
            cell = cells[f"{name}[{bit}]$sb_io"]
            require(cell["type"] == "SB_IO" and int(cell["parameters"]["PIN_TYPE"], 2) == 0b011001,
                    "different cold pin mode")
    copyfile(parent/"bench.sv", work/"bench.sv")


def replay(work, name, kind, stimulus, active):
    sub = work/name/kind
    sub.mkdir(parents=True)
    for f in ("routed.v", "bench.sv"):
        copyfile(work/f, sub/f)
    (sub/"stimulus.txt").write_text(stimulus)
    return simulate(sub, "routed", work.parent/(kind+".v"), active)


def case(item, build, out, hx, added):
    depth, _, key = item
    work, parent, row = out/key, build/key, hx["cases"][key]
    prepare(work, parent, row)
    active = dict(row["physical"], SB_RAM40_4K=depth//256)
    result = dict(routed=digest(work/"routed.v"), bench=digest(work/"bench.sv"), active=active)
    for name in ("base", "extra"):
        if name == "base":
            stimulus, expected = base(depth)
            raw, target = row["raw_io"], row["trace"]["sha256"]
            require(hash_text(stimulus) == row["sha256"]["stimulus.txt"], "base input mismatch")
        else:
            stimulus, expected, _ = vectors(depth)
            extra = added["cases"][key]["extra"]
            raw, target = extra["raw_io"], extra["expected"]
            require(hash_text(stimulus) == extra["inputs"], "extra input mismatch")
        require(hash_text(expected) == target, "oracle changed")
        path = dict(inputs=hash_text(stimulus), expected=target, cycles=len(stimulus.splitlines()))
        for kind in ("original", "control"):
            actual = replay(work, name, kind, stimulus, active)
            path[kind] = difference(actual, expected)
            if kind == "original":
                starts = initial_window(actual, expected)
                require(path[kind]["changed"] == sum(2*(step-1) for step in starts),
                        "unexpected differences after start")
        stock = path["original"]
        require(stock["sha256"] == raw["sha256"] and stock["changed"] == raw["initial_unknown_bits"]
                and stock["first"]["actual"] == raw["first"], "different original trace")
        result[name] = path
        print(key, name, "original", stock["changed"], "control", path["control"]["changed"], flush=True)
    # Toggle data bit zero on the first effective full write. This is a
    # separate faulty input on the same post-route model; keep the oracle.
    lines = stimulus.splitlines(keepends=True)
    require(lines[4] == "0 1 d 1 d 1231 ffff\n", "write stimulus drift")
    lines[4] = lines[4].replace("1231", "1230")
    bad = replay(work, "fault", "control", "".join(lines[:6]), active)
    wanted = "\n".join([*expected.splitlines()[:11], "END 6"])+"\n"
    result["fault"] = difference(bad, wanted)
    try:
        compare(bad, wanted, "bad data")
    except ValueError as error:
        require(str(error).startswith("bad data received 5 S 0001001000110000 "), str(error))
    else:
        raise ValueError("accepted wrong write")
    require(result["fault"]["changed"] == 4
            and bad.splitlines()[-2] == "6 S 0001001000110000 0001001000110000", "missed write fault")
    return key, result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--build", type=Path, help="trusted stage39b output directory")
    mode.add_argument("--model", type=Path, help="only run Pin.sv with a pinned cells_sim.v")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--jobs", type=int, default=1)
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True)
    if args.model:
        model = args.model.resolve(strict=True)
    else:
        _, model, versions = tools(out, resolve(MANIFEST))
    pin = probe(out, model)
    (out/"pin.json").write_text(json.dumps(pin, indent=2)+"\n")
    if not args.build:
        require(not args.compare, "comparison needs a full build")
        print(json.dumps(pin, indent=2))
        return
    _, hx, hashes = references()
    added_file = HERE.parent/"stage52ram"/"results.json"
    added = json.loads(added_file.read_bytes())
    built = json.loads((args.build/"results.json").read_bytes())
    versions["sha256"]["cells_sim"] = digest(model)
    require(versions == added["tools"] and hashes == added["sources"]
            and dict(built, compilers=hx["compilers"]) == hx, "different tools or 39b results")
    with ThreadPoolExecutor(args.jobs) as pool:
        cases = dict(pool.map(lambda item: case(item, args.build, out, hx, added), CASES))
    require(digest(model) == digest(out/"original.v") == ORIGINAL and digest(out/"control.v") == CONTROL,
            "model changed during simulation")
    report = dict(pin=pin, stage52ram=digest(added_file), tools=versions["versions"], cases=cases)
    (out/"results.json").write_text(json.dumps(report, indent=2, sort_keys=True)+"\n")
    require(all(c[k]["control"]["sha256"] == c[k]["expected"] for c in cases.values()
                for k in ("base", "extra")), "control differs; inspect results.json")
    if args.compare:
        require(report == json.loads((HERE/"results.json").read_bytes()), "cold report changed")


if __name__ == "__main__":
    main()
