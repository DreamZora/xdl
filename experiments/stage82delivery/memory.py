"""Measure whole-process peak KiB independently of the timing windows."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..stage74 import digest
from ..stage79a.__main__ import deliver, prepare
from ..stage79c.memory import inspect
from . import PHASES, reference, require


def measure(work, a, b, *, expected=None):
    ref = reference() if expected is None else expected
    require([digest(a), digest(b)] == ref["binaries"], "wrong release")
    binaries = dict(A=a, B=b, R=a)
    data = prepare(work, a)
    values = {}
    for name, item in data.items():
        folder, args, meta = item
        for exe in (a, b):
            deliver(item, name, exe, controls=True)
        require(meta == ref["cases"][name], name)
        *outputs, mapping = PHASES[name]
        flags = ["--verify-map", mapping]
        for fmt in sorted(outputs):
            flags.extend(["--verify-" + fmt, fmt])
        values[name] = []
        for order in ("ABR", "BRA", "RAB"):
            row = {}
            for label in order:
                cmd = [binaries[label], *args]
                phases = row[label] = {}
                for kind in PHASES[name]:
                    (folder/kind).unlink()
                    emit = cmd + ["--emit", kind, "-o", kind]
                    phases[kind] = inspect(folder, emit, label, "emit", meta)
                phases["verify"] = inspect(folder, cmd+flags, label, "verify", meta)
            values[name].append(dict(order=order, values=row))
    require([digest(a), digest(b)] == ref["binaries"], "changed programs")
    return dict(binaries=ref["binaries"], cases={k: v[2] for k, v in data.items()}, rss_kib=values)


def summary(data, *, expected=None):
    ref = reference() if expected is None else expected
    require(data["cases"] == ref["cases"] and data["binaries"] == ref["binaries"], "wrong workload")
    require(data["rss_kib"].keys() == PHASES.keys(), "missing memory case")
    results = {}
    for name, rows in data["rss_kib"].items():
        require([r["order"] for r in rows] == ["ABR", "BRA", "RAB"], "order")
        for r in rows:
            require(set(r["values"]) == set("ABR"), name)
            for phases in r["values"].values():
                require(set(phases) == {*PHASES[name], "verify"}
                        and all(type(x) is int and x > 0 for x in phases.values()), name)
        peak = {k: max(max(r["values"][k].values()) for r in rows) for k in "ABR"}
        results[name] = dict(peak_kib=peak, review=peak["B"] > 1.10*max(peak["A"], peak["R"]))
    return results


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for key in ("preview", "candidate"):
        cli.add_argument("--"+key, required=True, type=Path)
    config = cli.parse_args()
    with TemporaryDirectory() as tmp:
        sample = measure(Path(tmp), config.preview.resolve(), config.candidate.resolve())
        summary(sample)
        print(json.dumps(sample, sort_keys=True, indent=2))
