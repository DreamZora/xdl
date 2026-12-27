"""Independent event calendars and temporary fault drafts for stage 32."""
from itertools import product
from pathlib import Path
import json
import shutil

from experiments.stage8c.oracle import workload
from experiments.stage8c.simulation import RELAY
from xdl_tools.project import encoded, resolve


ROOT = Path(__file__).resolve().parents[2]


def events(folder, rows):
    output = folder/"events.jsonl"
    output.write_text("".join(json.dumps(r, separators=(",", ":"))+"\n" for r in rows))
    return output


def pipe(folder):
    dst = folder/"pipe"
    shutil.copytree(ROOT/"experiments/logical_project/workspace", dst)
    rows, result, pending = [], None, None
    for a, b in [*product(range(16), repeat=2), (0, 0)]:
        for clock in (0, 1):
            inputs = dict(clk=clock, lhs=a, rhs=b)
            if clock:
                result, pending = pending, a + b
            rows.append(dict(inputs=inputs, expect=dict(sum=result)))
    return dict(top=dst/"xdl.toml", events=events(folder, rows)), [
        (dst/"low/Lower.xdl", "slice(op.wide, 3, 0)", "slice(op.wide, 3, 0) ^ 1", "PipeAdd.narrow.lo"),
        (dst/"high/Upper.xdl", "bit_at(op.wide, 4)", "!bit_at(op.wide, 4)", "PipeAdd.carry.hi")]


def relay(folder):
    for path in RELAY.sources:
        shutil.copy(path, folder/path.name)
    top, *libs = [folder/path.name for path in RELAY.sources]
    rows, _ = workload(RELAY, quick=True)
    data = events(folder, (dict(inputs=p, expect=e) for p, e in rows))
    return dict(top=top, libs=libs, events=data), [
        (folder/"Producer.xdl", "ordinal +% 1", "ordinal +% 2", "Relay.source.ordinal"),
        (folder/"Consumer.xdl", "sum +% value", "sum +% last_word", "Relay.sink.sum")]


def inject(folder, changes):
    patches = {}
    for index, (file, old, new, _) in enumerate(changes):
        text = file.read_text()
        if text.count(old) != 1:
            raise ValueError(f"expected one replacement site in {file}")
        draft = folder/f"good{index}.xdl"
        draft.write_text(text)
        patches[file] = draft
        file.write_text(text.replace(old, new))
    return patches


def pin_test_copy(top, compiler):
    # Explicit fixture preparation only. The actual command always verifies existing locks.
    if top.suffix == ".toml":
        p = resolve(top, compiler=compiler)
        p.lockfile.write_bytes(encoded(p.lock()))
