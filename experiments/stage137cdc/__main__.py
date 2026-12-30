"""Check the same observations before and after removing the FIFO adapters."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..iteration.standalone import isolated_run
from ..rtl_map.audit import require
from ..stage5.runner import edit
from ..stage7a.runner import check_ports
from ..stage8c import bench
from ..stage8c.hardware import FILES, replay
from ..stage13.hardware import logic
from ..stage46e import PANEL
from ..stage46e.oracle import Calendar
from ..stage107.__main__ import write_rows
from ..stage126.imaging.traffic import calendar

HERE = Path(__file__).resolve().parent
SCAN = HERE.parent / "stage126/imaging/typed"
LAMPS = HERE.parent / "stage46e/reference"


def hardware(work, design, events, art, fault=None):
    costs = {}
    bench.prepare(work, design, events)
    for target, filename in FILES.items():
        (work / filename).write_text(art[target])
        replay(work, design, events, target, fault)
        if not fault:
            module = json.loads((work / "mapped.json").read_text())["modules"][design.top]
            check_ports(module, design.inputs, design.outputs)
            costs[target] = logic(module)
    return costs


def run(work, compiler, design, events, params, report):
    imaging = design.top == "scan"
    origin = SCAN if imaging else LAMPS
    top = f"{design.top}.xdl"
    libs = ["async_slot.xdl", "pick.xdl"] if imaging else []
    for name in libs:
        (work / name).write_bytes((origin / name).read_bytes())
    write_rows(work, (dict(inputs=pins, expect=want) for pins, want in events), "rows.jsonl")
    base = dict(version=1, top=top, libs=libs, params=params, emit=[*FILES, "ir"])
    req = dict(base, events="rows.jsonl")
    exe = isolated_run(work, compiler)

    def session(*requests, fail=False):
        data = "".join(json.dumps(x) + "\n" for x in requests).encode()
        rows = exe("--session-v1", data=data, status=int(fail)).splitlines()
        require(len(rows) == len(requests), "truncated session")
        return [json.loads(line) for line in rows]

    def check(result, typed):
        require(result["ok"], result.get("diagnostic"))
        art, trace = result["artifacts"], result["trace"]
        require(trace.pop() == dict(events=len(events), checked=len(events), engine="interpreter",
                                    status="ok"), "incomplete trace")
        for i, (actual, (_, wanted)) in enumerate(zip(trace, events, strict=True), 1):
            require(actual == dict(event=i, after=wanted), (actual, wanted))
        ir = art["ir"]
        unit = ir["definitions"][design.top] if imaging else ir
        channel = "link" if imaging else "commands"
        sigs = unit["signals"]
        for suffix in ("$head", "$data"):
            observed = sigs[channel + suffix].get("layout")
            if typed:
                want = sigs["src_data" if imaging else "pattern"]["layout"]
                require(observed == want and want["name"] == ("Grid" if imaging else "Pattern"),
                        (observed, want))
            else:
                require(observed is None, observed)
        return art

    (work / top).write_bytes((origin / top).read_bytes())
    old = check(session(req)[0], False)
    baseline = hardware(work, design, events, old)
    source = (HERE / top).read_text()
    (work / top).write_text(source)
    if imaging:
        bad = edit(source, "async_fifo[Grid, D]", "async_fifo[Transposed, D]")
        bad = edit(bad, "    interface Link", "    array Transposed[COLS, ROWS]: sint[W]\n    interface Link")
    else:
        bad = edit(source, "commands(request, pattern)", "commands(request, pack(pattern))")
    failure = dict(base, overlays={"/project/" + top: bad})
    first, rejected, recovered = session(req, failure, base, fail=True)
    cold, = session(failure, fail=True)
    require(not rejected["ok"] and rejected["diagnostic"]["code"] == "E_TYPE"
            and cold["diagnostic"] == rejected["diagnostic"], rejected)
    report["rejected"] = rejected["diagnostic"]["message"]
    candidate = check(first, True)
    require(recovered["ok"] and recovered["artifacts"] == candidate, "undo changed artifacts")
    costs = hardware(work, design, events, candidate)
    require(costs == baseline, (costs, baseline))
    report.update(cost=costs, params=params)

    if not imaging:
        # Permuting two halves at the external adapter is type-correct but wrong.
        swapped = edit(source, "commands.data.left, commands.data.right",
                       "commands.data.right, commands.data.left")
        fault = (109, "next_pattern", 132, 72)
        art, failed = session(dict(base, overlays={"/project/" + top: swapped}),
                              dict(req, overlays={"/project/" + top: swapped}), fail=True)
        require(art["ok"] and not failed["ok"], "expected logical error")
        diag = failed["diagnostic"]
        require(diag["code"] == "E_MISMATCH" and
                tuple(diag["event"][k] for k in ("index", "signal", "expected", "actual")) == fault, diag)
        hardware(work, design, events[:fault[0]], art["artifacts"], fault)
        report["fault"] = fault
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    binary = parser.parse_args().compiler.resolve(strict=True)
    for size in [(2, 3, 4, 4), (3, 5, 7, 2)]:
        image, rows, _, counts = calendar(*size)
        settings = dict(zip(("ROWS", "COLS", "W", "D"), size, strict=True))
        with TemporaryDirectory() as temp:
            print(json.dumps(run(Path(temp), binary, image, rows, settings, counts)), flush=True)
    rows, counts = Calendar(PANEL).run()
    with TemporaryDirectory() as temp:
        print(json.dumps(run(Path(temp), binary, PANEL, rows, {}, counts)))
