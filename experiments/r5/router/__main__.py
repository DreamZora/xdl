"""Exercise the MCU decoder directly with synthetic AHB and leaf signals."""
from argparse import ArgumentParser
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from ...baselines import runner
from ...stage5.runner import edit
from ...stage6a.oracle import vectors_text
from ...stage7a.runner import invoke, success
from ...stage7d.measure import digest, version
from ..generate import fabric
from . import INPUTS, OUTPUTS, VECTORS, first, rows


def mutations(fast):
    faults = {
        "raw_address": ("(haddr & 4294967292)", "haddr"),
        "mask": ("(lane == 2) ? 4 : 8", "(lane == 2) ? 4 : 4"),
        "drop_w": ("send_w & !target_wready", "send_w & !target_awready"),
        "repeat_aw": ("send_aw & !target_awready", "send_aw & !target_wready"),
        "address_on_wait": ("ready & (htrans != 0)", "htrans != 0"),
        "return_cycle": (f"let bypass = success & {int(fast)}",
                         f"let bypass = success & {int(not fast)}"),
        "miss_overlap": ("ready & (htrans != 0)", "!busy & (htrans != 0)"),
        "opcode": ("opcode ? 4 : 0", "opcode ? 0 : 0"),
        "ignore_apb_error": ("target_rresp != 0", "target_rresp == 3"),
        "ignore_rom_error": ("target_bresp != 0", "target_bresp == 3"),
        "short_error": ("drive hresp = invalid | bad | last_error", "drive hresp = invalid | bad"),
        "io_alias": ("slice(haddr, 31, 12) == 1", "slice(haddr, 30, 12) == 1"),
        "misaligned": ("(hsize == 1) & !bit_at(haddr, 0)", "(hsize == 1)"),
        "oversize": ("let aligned = full |", "let aligned = full | (hsize == 3) |"),
        "destructive_claim": (" | (slice(haddr, 31, 2) == 1054)", ""),
        "foreign_reply": ("get_r & target_rvalid", "get_r & (target_rvalid | s0_rvalid)"),
    }
    expected = first(fast)
    if faults.keys() != expected.keys():
        raise ValueError("fault list does not match predeclared first differences")
    return {key: ("AhbFabric.xum", *edit, expected[key]) for key, edit in faults.items()}


def confirm_overlap(work, binary, source, case, change):
    # Retain the original AR prediction as an independent observation. On the
    # same edge the stranded W is redirected and reported first by port order.
    _, old, new, _ = change
    source.write_text(edit(source.read_text(), old, new))
    prefix = SimpleNamespace(vectors=case.vectors[:3])
    (work / "prefix.jsonl").write_text(vectors_text(prefix, checks=False))
    command = [binary, source.name]
    raw = success(invoke(work, command, "--sim", "prefix.jsonl", "--engine", "interpreter"))
    line = json.loads(raw.splitlines()[2])
    keys = ("s0_wvalid", "s0_arvalid", "s1_wvalid")
    observed = {k: line["after"][k] for k in keys}
    if line["sample"] != 3 or observed != dict(s0_wvalid=1, s0_arvalid=1, s1_wvalid=0):
        raise ValueError(f"expected both channels to move to the wrong target: {line}")
    return observed


def check(binary, fast):
    with TemporaryDirectory() as tmp:
        source = Path(tmp) / "AhbFabric.xum"
        source.write_text(fabric(fast=fast))
        spec = SimpleNamespace(SOURCES=[source], INPUTS=INPUTS, OUTPUTS=OUTPUTS,
                               FAULTS=mutations(fast))
        case = runner.interface(spec, list(rows(fast)))
        engines = {"interpreter": binary}
        result = runner.execute(spec, case, engines, True)
        if result["vectors_sha256"] != VECTORS[fast]:
            raise ValueError("changed router stimulus or reference")
        result["samples"] = len(case.vectors)
        result["source_sha256"] = digest(source)
        result["faults"] = {k: runner.execute(spec, case, engines, True, k) for k in spec.FAULTS}
        result["address_on_wait_post3"] = confirm_overlap(Path(tmp), binary, source, case,
                                                         spec.FAULTS["address_on_wait"])
        return result


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    binary = args.compiler.resolve(strict=True)
    if args.json and args.json.resolve() == binary:
        parser.error("choose a report path distinct from the compiler")
    result = dict(version=version(binary, "--version"), interpreter=digest(binary))
    for mode, fast in [("registered", False), ("direct", True)]:
        report = check(binary, fast)
        print(f"AhbFabric {mode}: {report['samples']} samples, {len(report['faults'])} faults")
        result[mode] = report
    if result["interpreter"] != digest(binary):
        raise ValueError("compiler changed during test")
    if args.json:
        args.json.write_text(json.dumps(result, sort_keys=True, indent=2)+"\n")


if __name__ == "__main__":
    main()
