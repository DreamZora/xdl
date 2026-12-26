"""Drop a real RegFile write while leaving every retirement pin untouched."""

import json
from pathlib import Path
import re

from ...stage5.runner import edit
from ...stage7a.runner import invoke
from ..parts.oracle import PATTERNS, decode

ERROR = (r"Core32\.xdl:(\d+):\d+: E_MISMATCH: sample (\d+) phase=after "
         r"signal=(rd_data|next_pc|wdata|addr) expected=(\d+) actual=(\d+) "
         r"inputs=(\{.*\}) in Core32 \{\} \(end column \d+\)\n")


def consumed(rows, sample, kind):
    # Only a previous write still live in this program can affect a consumer.
    missing = set()
    for row in rows[:sample-1]:
        pins = row["expect"]
        if row["inputs"]["rst"]:
            missing.clear()
        elif pins["rd_we"]:
            update = missing.add if decode(pins["insn"])["kind"] == kind else missing.discard
            update(pins["rd"])
    # The address and store data can mismatch before the retirement sample.
    for row in rows[sample-1:]:
        if row["inputs"]["rst"]:
            break
        if row["expect"]["retire"]:
            insn = row["expect"]["insn"]
            sources = decode(insn)
            opcode = insn & 127
            uses_first = opcode in (3, 19, 35, 51, 99, 103)
            uses_second = opcode in (35, 51, 99)
            return ((uses_first and sources["rs1"] in missing) or
                    (uses_second and sources["rs2"] in missing))
    return False


def check(work: Path, command: list) -> dict:
    top = work / "Core32.xdl"
    text = top.read_text()
    rows = [json.loads(line) for line in (work / "vectors.jsonl").read_text().splitlines()]
    expected = [json.dumps(dict(sample=i, before=r.get("before"), after=r["expect"]),
                           sort_keys=True, separators=(",", ":")) for i, r in enumerate(rows, 1)]
    detected = {}
    try:
        for kind in (*range(1, 5), *range(11, 16), *range(19, 38)):
            name = PATTERNS[kind-1][0]
            top.write_text(edit(text, "we = writeback_en,", f"we = writeback_en & (kind != {kind}),"))
            result = invoke(work, command, "--sim", "vectors.jsonl")
            match = re.fullmatch(ERROR, result.stderr)
            if result.returncode != 1 or not match:
                raise ValueError(f"{name}: expected a consumer mismatch, got {result.stderr[:300]}")
            line, index, pin, want, actual, inputs = match.groups()
            sample = int(index)
            if not 1 <= sample <= len(rows):
                raise ValueError(f"{name}: invalid sample {sample}")
            row = rows[sample-1]
            if (int(line) < 1 or not text.splitlines()[int(line)-1].strip().startswith(f"drive {pin} = ")
                    or int(want) == int(actual) or int(want) != row["expect"][pin]
                    or json.loads(inputs) != row["inputs"] or not consumed(rows, sample, kind)
                    or result.stdout.splitlines() != expected[:sample-1]):
                raise ValueError(f"{name}: wrong first mismatch or prefix: {result.stderr[:300]}")
            detected[name] = sample
    finally:
        top.write_text(text)
    return detected
