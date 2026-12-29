"""Compare the installed 1.0.0 coding library with an explicitly supplied trial root."""
import json
from pathlib import Path

from ..stage78lang.replay import digest, require
from ..stage80direct.run import read
from ..stage80select.parameterized import ALL

HERE = Path(__file__).resolve().parent
ORIGINAL = HERE.parent / "stage80select/library/results.json.gz"
DIRECT = HERE.parent / "stage80direct/results.json.gz"
NATIVE = HERE.parent / "stage80native/results.json.gz"
REFERENCE = {"std.coding": DIRECT, "native.coding": NATIVE}


def sources(root):
    files = ("std/XMux.xdl", "std/XOneHotDecode.xdl", "std/XPad64.xdl", "std/XIndexValid.xdl",
             "std/coding.xdl", "native/coding.xdl")
    return {name: digest(root / name) for name in files}


def cost(previous, fixed):
    """Compare the same specialization and format before and after the library edit."""
    cells = depth = rows = lost = hardware = 0
    require(set(previous) == set(fixed) == {case.key for case in ALL}, "incomplete cases")
    for case in ALL:
        before, after = previous[case.key], fixed[case.key]
        for name in ("vectors", "known", "rows", "invalid", "interpreter", "orc", "max_node_width"):
            require(before[name] == after[name], (case.key, name))
        if case.w == 65:
            require("hardware" not in after and "events" not in after, "wide coverage")
            continue
        require(not after["events"]["lost"], case.key)
        rows += after["rows"]
        lost += before["events"]["lost"].get("valid", {}).get("rows", 0)
        require(after["hardware"].keys() == before["hardware"].keys() and
                len(after["hardware"]) == 4, case.key)
        for fmt, result in after["hardware"].items():
            for phase in ("pre", "post"):
                require(result[phase] == dict(trace=after["events"]["trace"], lost={}),
                        (case.key, fmt, phase))
            new, old = result["cost"], before["hardware"][fmt]["cost"]
            require(old["flops"] == new["flops"] == 0, case.key)
            require(0 <= new["depth"] <= old["depth"] and
                    0 <= new["combinational"] <= old["combinational"], (case.key, fmt, old, new))
            hardware += 1
            cells += new["combinational"] < old["combinational"]
            depth += new["depth"] < old["depth"]
    return dict(hardware=hardware, rows=rows, recovered=lost, smaller=cells, shorter=depth)


def audit(report, root, compiler, orc):
    """Check replay provenance, imported files, all traces, refusals and individual costs."""
    require(report["compiler"] == compiler and report["orc"] == orc and compiler != orc,
            "compiler identities")
    require(report["source"] == sources(root), "different coding library")
    masks = json.loads((HERE.parent / "release_std/boundaries.json").read_bytes())
    require(report["masks"] == {name: masks[name] for name in ("XMux", "XOneHotDecode")},
            "incomplete trinary masks")
    require(report["runs"].keys() == REFERENCE.keys(), "missing catalog")
    original = read(ORIGINAL)["original"]
    summaries = {}
    for key, reference in REFERENCE.items():
        previous = read(reference)
        row = report["runs"][key]
        require(report["tools"] == previous["tools"], "toolchain changed")
        summaries[key] = cost(original, row["cases"])
        require(row == {k: previous[k] for k in ("errors", "private", "faults", "cases")},
                key + " differs from the independently checked direct implementation")
    return summaries
