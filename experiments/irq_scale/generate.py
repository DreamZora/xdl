"""Emit ordinary Xumi for up to 32 banks of 32 synchronous interrupt sources."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[2] / "examples" / "irq_scale"


def packed(bits):
    if len(bits) == 1:
        return bits[0]
    half = len(bits) // 2
    return f"cat({packed(bits[half:])}, {packed(bits[:half])})"


def mux(values, default="0"):
    return " :\n            ".join([*(f"{p} ? {v}" for p, v in values), default])


def bank():
    lines = [
        "module IrqBank(",
        "    in clk: clock, in rst: bit, in events: uint[32], in take: bit,",
        "    in configure: bit, in mask: uint[32],",
        "    out pending: uint[32], out enabled: uint[32], out irq: bit, out winner: uint[5]",
        ") {",
        "    sync rising(clk) reset high(rst) {",
        "        reg enables: uint[32] = 0",
    ]
    pending = packed([f"line{i}.pending" for i in range(32)])
    selected = mux(((f"bit_at(active, {i})", i) for i in range(32)), "slice(events, 4, 0) & 0")
    lines += [f"        let marked = {pending}",
              "        let active = marked & enables",
              f"        let selected = {selected}"]
    for i in range(32):
        lines += [f"        inst line{i} = IrqCell(clk = clk, rst = rst, pulse = bit_at(events, {i}),",
                  f"                              take = take & (selected == {i}))"]
    lines += ["        next enables = configure ? mask : enables",
              "        drive pending = marked", "        drive enabled = enables",
              "        drive irq = active != 0", "        drive winner = selected", "    }", "}"]
    return "\n".join(lines) + "\n"


def tree(banks):
    lines = ["module IrqTree(", "    in clk: clock, in rst: bit, in bank: uint[5],",
             "    in configure: bit, in mask: uint[32], in claim: bit,"]
    lines.extend(f"    in events{i}: uint[32]," for i in range(banks))
    lines += ["    out pending: uint[32], out enabled: uint[32],",
              "    out irq: bit, out winner: uint[10], out accepted: bit",
              ") {", "    sync rising(clk) reset high(rst) {"]
    requests = " | ".join(f"group{i}.irq" for i in range(banks))
    selected = mux(((f"group{i}.irq", i) for i in range(banks)), "bank & 0")
    lane = mux((f"group{i}.irq", f"group{i}.winner") for i in range(banks))
    lines += [f"        let any_irq = {requests}", "        let grant = any_irq & claim",
              f"        let chosen = {selected}", f"        let lane = {lane}"]
    for i in range(banks):
        lines += [f"        inst group{i} = IrqBank(clk = clk, rst = rst, events = events{i},",
                  f"                               configure = configure & (bank == {i}), mask = mask,",
                  f"                               take = grant & (chosen == {i}))"]
    for key in ("pending", "enabled"):
        select = mux((f"(bank == {i})", f"group{i}.{key}") for i in range(banks))
        lines.append(f"        drive {key} = {select}")
    lines += ["        drive irq = any_irq", "        drive winner = cat(chosen, lane)",
              "        drive accepted = grant", "    }", "}"]
    return "\n".join(lines) + "\n"


def materialize(work, banks=32):
    if type(banks) is not int or not 1 <= banks <= 32:
        raise ValueError("expected 1 to 32 banks")
    sources = {"IrqTree.xum": tree(banks), "IrqBank.xum": bank(),
               "IrqCell.xum": (SOURCE / "IrqCell.xum").read_text()}
    for name, text in sources.items():
        (work / name).write_text(text)
    manifest = dict(version=1, top="IrqTree", libraries=["IrqBank", "IrqCell"],
                    clock="clk", reset="rst", banks=banks, sources_per_bank=32,
                    sources={n: sha256(s.encode()).hexdigest() for n, s in sources.items()})
    (work / "project.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    return "IrqTree"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--banks", type=int, choices=range(1, 33), default=32)
    args = parser.parse_args()
    args.directory.mkdir(parents=True, exist_ok=True)
    if any(args.directory.iterdir()):
        parser.error("expected an empty directory")
    print(materialize(args.directory, args.banks))
