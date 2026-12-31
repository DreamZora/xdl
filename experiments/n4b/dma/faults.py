"""Check first divergence on source edits, separately reject malformed peers."""
from argparse import ArgumentParser
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from ...axi_lite.replay import simulation
from ...baselines.runner import check_fault
from ...r6c.protocol import check
from ...stage5.runner import edit
from ...stage6a.oracle import vectors_text
from ...stage7a.runner import invoke
from ...stage7d.measure import digest
from . import PLAN, SOURCE, stage_sources
from .vectors import BASE, suite

FAULTS = {
    "wrong_input": ("base +% 64", "base +% 68", (32, "after", "araddr", BASE+64, BASE+68)),
    "miss_r_error": ("poisoned | bad", "bad", (176, "after", "busy", 0, 1)),
    "live_base": ("home +% 512", "base +% 512", (2558, "after", "awaddr", BASE+512, 512)),
    "drop_w": ("take_w | collect", "offer_w | collect", (2564, "after", "wdata", 4532, 4294953986)),
    "overwrite_guard": ("at_end ? plan.mask", "at_end ? 15", (3455, "after", "wstrb", 7, 15)),
    "finish_on_w": ("next phase = idle ?", "next phase = (sent & last_chunk & !words) ? SUCCESS : idle ?",
                    (3456, "after", "busy", 1, 0)),
    "miss_b_error": ("bid | (bresp != 0)", "bid | (bresp == 1)", (5762, "after", "busy", 0, 1)),
}


def violations(rows, starts):
    # Replace one real response error with an illegal ID or LAST indication.
    for pin in ("rid", "rlast", "bid"):
        read = pin != "bid"
        key = "rresp" if read else "bresp"
        case = rows[:starts["retry_after_read" if read else "retry_after_write"]-1]
        i = next(n for n, (pins, _, _) in enumerate(case) if pins[key])
        pins, post, pre = case[i]
        case[i] = pins | {key: 0, pin: 1}, post, pre
        yield pin, case


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    binary = args.compiler.resolve(strict=True)
    if args.json and args.json.resolve() in (binary, SOURCE, PLAN):
        parser.error("choose a separate output path")
    rows, starts = suite()
    with TemporaryDirectory() as temp:
        work = Path(temp)
        top, *libs = stage_sources(work)
        cmd = [binary, top.name, *[arg for f in libs for arg in ("--lib", f.name)]]
        path = work/"vectors.jsonl"
        case = SimpleNamespace(vectors=rows)
        path.write_text(vectors_text(case))
        report = dict(compiler=digest(binary), source=digest(top), vectors_sha256=digest(path),
                      edits={}, peer={})
        text = top.read_text()
        for name, (old, new, fault) in FAULTS.items():
            top.write_text(edit(text, old, new))
            proc = invoke(work, cmd, "--sim", path.name, "--engine", "interpreter",
                          "--batch-size", "64", timeout=120)
            location = check_fault(proc, cmd, case, fault)
            report["edits"][name] = dict(edit_line=text[:text.index(old)].count("\n")+1,
                                         diagnostic=location, first_difference=list(fault))
        top.write_text(text)
        for pin, trace in violations(rows, starts):
            path.write_text(vectors_text(SimpleNamespace(vectors=trace)))
            observed = simulation(work, cmd, "interpreter", trace)
            try:
                check(observed)
            except ValueError as exc:
                if f" {pin}:" not in str(exc):
                    raise
                report["peer"][pin] = dict(samples=len(trace), vectors_sha256=digest(path), error=str(exc))
            else:
                raise ValueError(f"missed {pin} error")
    if report["compiler"] != digest(binary) or digest(SOURCE) != report["source"]:
        raise ValueError("source or compiler changed")
    print(len(FAULTS), "edits detected,", len(report["peer"]), "peer violations rejected")
    if args.json:
        args.json.write_text(json.dumps(report, indent=2, sort_keys=True)+"\n")


if __name__ == "__main__":
    main()
