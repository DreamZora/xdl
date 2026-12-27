"""Check the two RAM boundaries on both clock edges and the independent N5 software result."""
import argparse
import json
from pathlib import Path

from ..n5.build import BASE, BLOB, digest, verify
from ..n5.reference.__main__ import bus, inputs, conv, stages
from .system import HERE, RAM


def lane0(value):
    value &= (1 << 34) - 1
    return value - (1 << 34) if value >> 33 else value


def pairs(path):
    with path.open() as source:
        for pos, neg in zip(source, source, strict=True):
            _, edge, tick, *p = pos.split()
            _, edge2, tick2, *n = neg.split()
            if edge != "P" or edge2 != "N" or int(tick2) != int(tick)+1:
                raise ValueError(f"bad edge after {tick}")
            yield int(tick), [int(x, 16) for x in p], [int(x, 16) for x in n]


def inspect(rows):
    memory = [None]*16
    writes = reads = collisions = unwritten = fall_errors = errors = current = 0
    first = previous = last = None
    for tick, p, n in rows:
        re, ra, we, wa, wd, valid, data, _, power, *internal = p
        if power or valid != (previous is not None) or (last is not None and tick <= last):
            raise ValueError(f"power, tick or delayed read enable changed at {tick}")
        last = tick
        if internal:
            w, a, d, r, b, *stored = internal
            if w != we or r != re or we and (a, d) != (wa, wd) or re and b != ra:
                raise ValueError(f"input latches at {tick}")
            if len(stored) != 3 or any(word is not None and word != observed
                                       for word, observed in zip(memory[:3], stored, strict=True)):
                raise ValueError(f"storage at {tick}")
        if valid:
            address, expected = previous
            if n[7] != data:
                raise ValueError(f"downstream capture changed at {tick}")
            if expected != data:
                errors += 1
                current += int(re and data == memory[ra])
                if first is None:
                    first = dict(capture=tick, issued_to=address, next_address=ra,
                                 expected=lane0(expected), actual=lane0(data))
        previous = None
        if re:
            reads += 1
            collisions += int(we and ra == wa)
            if memory[ra] is None:
                unwritten += 1
                raise ValueError(f"read from unwritten row at {tick}")
            previous = (ra, memory[ra])
            fall_errors += int(n[6] != memory[ra])
        if we:
            writes += 1
            memory[wa] = wd
    if previous is not None:
        raise ValueError("trace ended before capture")
    return dict(reads=reads, writes=writes, collisions=collisions, unwritten=unwritten,
                falling_errors=fall_errors, capture_errors=errors, matched_current_read=current, first=first)


def check(root, modes):
    verify()
    reference = json.loads((HERE.parent / "n5/results.json").read_text())["models"]
    features, weights = inputs(BASE)
    expected = conv(features, weights)
    report = dict(trace_bin=digest(BLOB), ram=digest(RAM), experiments={}, models={})
    for name in modes:
        path = root / name
        model = "obs" if name in ("original", "default", "explicit") else "fpga"
        core, trace = path / "core.log", path / "trace.log"
        record = json.loads((path / "identity.json").read_text())
        if (record["core"] != reference[model]["paired"] or record["returncode"] != int(model == "obs")
                or record["core"] != digest(core) or record["trace"] != digest(trace)):
            raise ValueError(f"unexpected {name} log")
        if model not in report["models"]:
            output = bus(core, features, weights, expected)
            pipeline = stages(core, features, weights)
            if output != reference[model]["output"] or pipeline != reference[model]["stages"]:
                raise ValueError(f"output or pipeline changed for {model}")
            report["models"][model] = dict(output=output, stages=pipeline)
        if name != "original":
            counter = inspect(pairs(trace))
            want = 58328 if model == "obs" else 0
            if (counter["reads"], counter["writes"], counter["collisions"], counter["falling_errors"],
                    counter["capture_errors"], counter["matched_current_read"]) != (58464, 58464, 0, 0, want, want):
                raise ValueError(f"{name}: {counter}")
            record["observations"] = counter
        report["experiments"][name] = record
    if report["experiments"]["default"]["trace"] != report["experiments"]["explicit"]["trace"]:
        raise ValueError("changing model file order changed the result")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--migration", action="store_true")
    args = parser.parse_args()
    modes = ["original", "default", "explicit", "sample"]
    if args.migration:
        modes.append("migration")
    result = check(args.root, modes)
    (args.root / "analysis.json").write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
