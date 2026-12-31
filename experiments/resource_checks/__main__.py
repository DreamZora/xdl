"""Record repeatable CLI report digests and paired, end-to-end process times."""

import argparse
import json
import platform
import subprocess
import sys
from time import perf_counter_ns

from . import ALL, COMPILER, MAC, RAM, RELAY, ROM

CASES = {
    "ram3": [RAM, "-P", "D=3"],
    "ram5": [RAM, "-P", "D=5"],
    "rom": [ROM, "--image", "CODE=examples/storage/rom.hex"],
    "mac": MAC,
    "rig": ["experiments/hierarchy_probe/rig/xumi.toml"],
    "packages": ["experiments/stage14/xumi.toml"],
    "tile": ["examples/conv/TileQueue.xum"],
    "relay": RELAY,
    "latch": ["examples/clocks/high.xum"],
}


def run(compiler, args):
    samples, stable = [], {}
    for i in range(7):
        pair = {}
        for synth in (False, True) if i % 2 == 0 else (True, False):
            command = [sys.executable, "-m", "xumi_tools.resources", "--compiler", compiler, *args]
            start = perf_counter_ns()
            output = subprocess.check_output(command + (ALL if synth else []), timeout=180)
            pair[synth] = perf_counter_ns() - start
            report = json.loads(output)
            if report != stable.setdefault(synth, report):
                raise ValueError(f"different cold report: {command}")
        samples.append([pair[False], pair[True]])
    bare, full = stable[False], stable[True]
    for key in ("inputs", "outputs", "ir_sha256", "netmap_sha256", "estimate", "definitions", "paths"):
        if bare[key] != full[key]:
            raise ValueError(f"{key} changed under synthesis")
    if bare["generic"] or set(full["generic"]) != {"sv", "v", "rtlil", "gates"}:
        raise ValueError("unexpected target set")
    measured = {}
    for target, data in full["generic"].items():
        raw, mapped = data["raw"], data["mapped"]
        if raw["bank_mismatches"] or data["warnings"]:
            raise ValueError(f"inspect {target} warnings and storage on {args}")
        measured[target] = dict(
            **{k: raw[k] for k in ("storage_bits", "read_ports", "write_ports", "multipliers")},
            **{k: mapped[k] for k in ("flops", "latches", "comb_cells", "comb_levels")})
    row = dict(args=args, inputs_sha256=full["inputs_sha256"], estimate=full["estimate"],
               reports_sha256=[r["report_sha256"] for r in (bare, full)],
               paths=len(full["paths"]), definitions=len(full["definitions"]),
               generic=measured, samples_ns=samples)
    return dict(compiler=full["compiler"], yosys=full["yosys"]), row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", default=COMPILER)
    args = parser.parse_args()
    rows = {}
    tools = None
    for case, options in CASES.items():
        current, rows[case] = run(args.compiler, options)
        if tools and current != tools:
            raise ValueError("tool identity changed")
        tools = current
    print(json.dumps(dict(python=platform.python_version(), tools=tools, cases=rows),
                     sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
