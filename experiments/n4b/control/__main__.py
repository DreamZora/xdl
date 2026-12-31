"""Standalone register and 4 KiB shared page checks, prior to system integration."""
from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from ...baselines import runner
from ...example_history import ROOT
from ...r6c.control.verify import hardware
from ...r6c.shared.__main__ import coverage
from ...stage5.runner import edit
from ...stage7a.runner import invoke
from ...stage7d.measure import digest, version
from ...stage8b.system import image_text
from . import INPUTS, OUTPUTS, RAM_INPUTS, RAM_OUTPUTS, SOURCES, stage_sources
from .vectors import BASE, SECOND, IMAGE, control, memory

# First differing observation at the injected source, 1-based.
CONTROL = {
    "forget_aw": ("have_aw ? saved_addr : awaddr", "awaddr", (3, "after", "bresp", 0, 2)),
    "forget_word": ("have_w ? saved_word : wdata", "wdata", (7, "after", "base", SECOND, 0)),
    "read_new": ("(araddr == BASE) ? address", "(araddr == BASE) ? word", (7, "after", "rdata", BASE, SECOND)),
    "repeat_start": ("next launch = commit & begin_task", "next launch = (commit & begin_task) | (launch & !bready)",
                     (10, "after", "start", 0, 1)),
    "busy": ("full & !busy &", "full &", (12, "after", "bresp", 2, 0)),
    "change_pending": ("(addr == BASE) & !done & !error", "(addr == BASE)", (18, "after", "bresp", 2, 0)),
    "extra_ack": ("(word == 2) & (done | error)", "(word == 2)", (27, "after", "bresp", 2, 0)),
}
PAGE = {
    "starvation": ("dma & (!cpu | prefer_dma)", "dma & !cpu", (3, "after", "grant_dma", 1, 0)),
    "lost_lane": ("bit_at(mask, 0) ? 255 : zero", "zero", (11, "after", "rd_data", 0xde34be78, 0xde34be8e)),
    "ignore_injection": ("bad_write | fail_b", "bad_write", (27, "after", "d_bresp", 2, 0)),
    "repeat_injection": ("next injected = injected | fail_b", "next injected = 0", (36, "after", "d_bresp", 0, 2)),
    "allow_crossing": ("d_awlen)) < 1024)", "d_awlen)) <= 1024)", (48, "after", "grant_error", 1, 0)),
    "short_scan": ("scan ? scan_addr", "scan ? (scan_addr & 255)", (340, "before", "probe", 0x79440fd9, 0x20304054)),
}


def registers(engines, quick):
    spec = SimpleNamespace(SOURCES=[str(ROOT / "examples/n4b" / SOURCES[0])], GRAPH={"ConvControl": {}},
                           INPUTS=INPUTS, OUTPUTS=OUTPUTS,
                           FAULTS={k: (SOURCES[0], *v) for k, v in CONTROL.items()})
    rows, counters = control()
    case = runner.interface(spec, rows)
    result = runner.execute(spec, case, engines, quick=True)
    result["coverage"] = counters
    if not quick:
        result.update(hardware(spec, case, engines["interpreter"]))
    result["faults"] = {name: runner.execute(spec, case, engines, quick, name) for name in CONTROL}
    print("ConvControl", len(rows), "samples", len(CONTROL), "faults PASS", flush=True)
    return result


def page(engines):
    with TemporaryDirectory(prefix="xumi-n4b-ram-") as tmp:
        work = Path(tmp)
        _, source = stage_sources(work)
        spec = SimpleNamespace(SOURCES=[source.name], INPUTS=RAM_INPUTS, OUTPUTS=RAM_OUTPUTS)
        rows = list(memory())
        case = runner.interface(spec, rows)
        vec = work/"vectors.jsonl"
        vec.write_text(runner.vectors_text(case))
        (work/"data.hex").write_text(image_text(IMAGE))
        command = [engines["interpreter"], source.name, "--image", "DATA=data.hex"]
        observed = runner.simulation(work, command, "interpreter", rows)
        report = dict(source_sha256=digest(source), vectors_sha256=digest(vec),
                      initial_sha256=sha256(IMAGE).hexdigest(), coverage=coverage(observed),
                      faults={}, orc="unchecked")
        scanned = b"".join(a["probe"].to_bytes(4, "little") for p, a, _ in observed if p["scan"])
        report["final_sha256"] = sha256(scanned).hexdigest()
        if "orc" in engines:
            proc = invoke(work, [engines["orc"], *command[1:]], "--sim", vec.name, "--engine", "orc")
            if (proc.returncode != 1 or proc.stdout
                    or "E_TARGET: LLVM ORC does not support memory cells" not in proc.stderr):
                raise ValueError(f"unexpected ORC status: {proc.stderr[:300]}")
            report["orc"] = dict(diagnostic=proc.stderr.strip(), samples=0)
        original = source.read_text()
        for name, (src, bad, first) in PAGE.items():
            source.write_text(edit(original, src, bad))
            proc = invoke(work, command, "--sim", vec.name, "--batch-size", "64")
            location = runner.check_fault(proc, command, case, first)
            report["faults"][name] = dict(line=original[:original.index(src)].count("\n")+1,
                                         diagnostic=location, first_difference=first)
        print("SharedRam", len(rows), "samples", len(PAGE), "faults PASS", flush=True)
        return report


def main():
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    cli.add_argument("--orc", type=Path)
    cli.add_argument("--quick", action="store_true", help="skip standalone ConvControl hardware")
    cli.add_argument("--json", type=Path)
    args = cli.parse_args()
    engines = dict(interpreter=args.compiler.resolve(strict=True))
    if args.orc:
        engines["orc"] = args.orc.resolve(strict=True)
    if args.json and args.json.resolve() in engines.values():
        cli.error("choose a separate output")
    versions = dict(xumi=version(engines["interpreter"], "--version"))
    if not args.quick:
        versions.update(yosys=version("yosys", "-V"), iverilog=version("iverilog", "-V"), vvp=version("vvp", "-V"))
    hashes = {k: digest(v) for k, v in engines.items()}
    report = dict(engines=hashes, tools=versions, control=registers(engines, args.quick), ram=page(engines))
    if hashes != {k: digest(v) for k, v in engines.items()}:
        raise ValueError("compiler changed during replay")
    if args.json:
        args.json.write_text(json.dumps(report, indent=2, sort_keys=True)+"\n")


if __name__ == "__main__":
    main()
