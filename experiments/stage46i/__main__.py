"""Reproduce one-reader one-writer RAM measurements with actual std.memory imports."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.legacy_release import ROOT as V1
from ..rtl_map.audit import require
from ..stage5.runner import edit
from ..stage7a.runner import invoke, success
from ..stage7d.measure import digest, version
from ..stage8b.simulation.runner import events
from ..stage8b.simulation.trace import samples
from ..stage8b.storage.oracle import Case as Ram
from . import CASES, HERE, LIB, LINE
from .hardware import verify
from .oracle import generate
from .project import export, invalid, prepare


def mistakes(c):
    old, new = ("xxxxxxxx", "x0x0x1x1") if c == LINE else ("x0x1x0x0x1x1", "xxxxxxxxxxxx")
    merged = "x0x0x1x1" if c == LINE else "x0x1x0x0x1x1"
    return {
        "policy": (c.member, c.mode, "read_new" if c == LINE else "read_old",
                   (3, "after", c.pin, old, new)),
        "mask": (c.member, "we, mask)", "we)",
                 (4 if c == LINE else 3, "after", c.pin, merged, f"{0xBAD & c.full:0{c.width}b}")),
        "boundary": ("XBankSplit", "!lower", "(addr > L)", (5, "after", "hit", "1", "0")),
    }


def simulate(work, cmd, c, rows, orc):
    events(work, cmd, rows, c.ports[1])
    events(work, cmd, rows, c.ports[1], detailed=False)
    (work/"samples.jsonl").write_text(samples(rows[:2]))
    result = invoke(work, cmd, "--sim", "samples.jsonl")
    require(result.returncode == 1 and
            f"E_UNINITIALIZED: sample 2: unknown bits on output {c.pin}" in result.stderr,
            result.stderr)
    report = dict(events=2*len(rows), implicit=result.stderr.strip())
    if orc:
        error = invoke(work, [orc, *cmd[1:]], "--sim", "samples.jsonl", "--engine", "orc")
        require(error.returncode == 1 and "E_TARGET: LLVM ORC does not support memory "
                in error.stderr and not error.stdout, error.stderr)
        report["orc"] = error.stderr.strip()
    return report


def run(c, compiler, orc):
    rows, counts = generate(c)
    report = dict(inputs=counts, faults={})
    for mode in ("inline", "first", "library"):
        library = mode != "inline"
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            cmd = prepare(work, compiler, c, library)
            if mode == "first":
                (work/LIB/"XBankSplit.xum").write_bytes((HERE/"reference/XBankSplit.xum").read_bytes())
            build = export(work, cmd, c, library)
            simulation = simulate(work, cmd, c, rows, orc)
            hw = verify(work, c, rows, library)
            report[mode] = dict(build=build, simulation=simulation, hardware=hw)
            print(c.top, mode, {k: v["mapped"] for k, v in hw.items()}, flush=True)
            if mode != "library":
                continue
            report["invalid"] = invalid(work, cmd, c)
            for key, (member, old, new, first) in mistakes(c).items():
                source = work/LIB/(member+".xum")
                text = source.read_text()
                source.write_text(edit(text, old, new))
                export(work, cmd, c, library, key)
                prefix = rows[:first[0]]
                events(work, cmd, prefix, c.ports[1], expected=first)
                hardware = verify(work, c, prefix, library, first)
                report["faults"][key] = dict(interpreter=list(first), hardware=hardware)
                source.write_text(text)
                require(export(work, cmd, c, library) == build, "stale output after recovery")
                events(work, cmd, prefix, c.ports[1])
    return report


def components(compiler):
    cases = {}
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        for c in CASES:
            for width, depth in ((1, 1), (8, 3), (17, 8)):
                ram = Ram(c.mode, width, depth)
                cmd = [compiler, V1/LIB/(c.member+".xum"), "-P", f"W={width}", "-P", f"D={depth}"]
                rows = ram.rows()
                events(work, cmd, rows, ram.ports[1])
                cases[ram.name] = len(rows)
        checked = 0
        for low in range(1, 9):
            for high in range(1, 9):
                cmd = [compiler, V1/LIB/"XBankSplit.xum", "-P", f"L={low}", "-P", f"H={high}"]
                pins = [dict(enable=e, addr=a) for e in (0, 1)
                        for a in range(1 << (low+high-1).bit_length())]
                file = work/"decode.jsonl"
                file.write_text("".join(json.dumps(dict(inputs=p))+"\n" for p in pins))
                trace = success(invoke(work, cmd, "--sim", file.name)).splitlines()
                require(json.loads(trace.pop()) == dict(samples=len(pins), checked=0, status="ok",
                                                       engine="interpreter"), "decoder run")
                for p, line in zip(pins, trace, strict=True):
                    a, en = p["addr"], p["enable"]
                    q = json.loads(line)["after"]
                    require(q["lo"] == int(en and a < low) and q["hi"] == int(en and low <= a < low+high)
                            and (not q["lo"] or q["lo_row"] == a)
                            and (not q["hi"] or q["hi_row"] == a-low)
                            and (low > 1 or q["lo_row"] == 0) and (high > 1 or q["hi_row"] == 0),
                            "incorrect bank or row")
                    checked += 1
    return dict(ram=cases, decoder_inputs=checked)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    cli.add_argument("--orc", type=Path)
    cli.add_argument("--jobs", type=int, choices=(1, 2), default=1)
    cli.add_argument("--json", type=Path)
    cli.add_argument("--compare", action="store_true")
    args = cli.parse_args()
    compiler = args.compiler.resolve(strict=True)
    orc = args.orc and args.orc.resolve(strict=True)
    tools = dict(xumi=digest(compiler), orc=orc and digest(orc), yosys=version("yosys", "-V"),
                 iverilog=version("iverilog", "-V"))
    data = dict(tools=tools, components=components(compiler))
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        tasks = {c.name: pool.submit(run, c, compiler, orc) for c in CASES}
        data["cases"] = {k: v.result() for k, v in tasks.items()}
    require(tools["xumi"] == digest(compiler) and (not orc or tools["orc"] == digest(orc)),
            "compiler changed")
    if args.json:
        args.json.write_text(json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False)+"\n")
    if args.compare:
        saved = json.loads((HERE/"results.json").read_text())
        for key in ("xumi", "orc"):
            print(f"different {key}", saved["tools"][key] != tools[key])
            saved["tools"][key] = tools[key]
        if not orc:
            print("ORC not tested")
            for entry in saved["cases"].values():
                for mode in ("inline", "first", "library"):
                    entry[mode]["simulation"].pop("orc", None)
        require(saved == data, "changed memory report")


if __name__ == "__main__":
    main()
