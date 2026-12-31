"""Cross-feature regression: capture a frame or just its selected reading."""
import argparse
import json
from pathlib import Path
import random
import subprocess
from tempfile import TemporaryDirectory

from experiments.stage103.delivery.isolate import playback
from experiments.stage113.synth import compare

HERE = Path("examples/sampling")
TOP = HERE / "typed/readout.xum"
SLOT = HERE / "slot.xum"


def vectors(rows, cols, width):
    """Drive a producer that never retracts a stalled frame. Reset cancels it."""
    rand = random.Random(115)
    cb, rb = max(1, (cols - 1).bit_length()), max(1, (rows - 1).bit_length())
    count = 1 << (rb + cb)
    held = None
    stage = None
    index = 0
    cases = []

    def outputs():
        return dict(request_ready=int(stage is None or take), reply_valid=int(stage is not None),
                    reply_value=stage[0] if stage else 0, reply_hit=stage[1] if stage else 0)

    for i in range(257):
        rst = i in (0, 19, 67)
        take = int(i >= 252 or i not in (2, 3, 18, 66) and i % 5 != 3)
        if held is None and i < 252 and i % 9 != 7:
            words = [rand.randrange(1 << width) for _ in range(rows * cols)]
            if i == 0:
                words[0] = 0
            if i == 1:
                words[0] = 1 << (width - 1)
            held = (words, index % count)
        data, pos = held or ([0] * (rows * cols), 0)
        x = dict(rst=int(rst), request_valid=int(held is not None), reply_ready=take,
                 request_cursor=pos, request_words=sum(v << (j * width) for j, v in enumerate(data)))
        item = dict(inputs=x)
        if i:
            item["before"] = outputs()
        if rst:
            stage = held = None
        elif outputs()["request_ready"]:
            stage = None
            if held:
                r, c = divmod(pos, 1 << cb)
                stage = (data[r * cols + c], 1) if r < rows and c < cols else (0, 0)
                index += 1
                held = None
        item["expect"] = outputs()
        cases.append(item)
    return cases


def trial(compiler, jit, r, c, w):
    labels = ("buffered", "typed")
    params = ["-P", f"ROWS={r}", "-P", f"COLS={c}", "-P", f"W={w}"]
    args = ["--lib", SLOT, *params]
    cases = vectors(r, c, w)
    raw = "".join(json.dumps(row, separators=(",", ":"))+"\n" for row in cases).encode()
    ports = dict(clk=1, rst=1, request_valid=1, reply_ready=1, request_words=r*c*w,
                 request_cursor=max(1,(r-1).bit_length())+max(1,(c-1).bit_length()))
    out = dict(request_ready=1, reply_valid=1, reply_value=w, reply_hit=1)
    options = list(map(str, args))
    for label, side in zip(labels, ("--old", "--new")):
        leaf = HERE / label / "pick.xum"
        options += [side, "--lib", str(leaf)]
        cmd = [TOP, *args, "--lib", leaf]
        for exe, engine in [(compiler, "interpreter"), (jit, "orc")]:
            result = subprocess.check_output([exe, *cmd, "--sim", "-", "--engine", engine], input=raw)
            for sample, (line, row) in enumerate(zip(result.splitlines()[:-1], cases, strict=True), 1):
                if json.loads(line) != dict(before=row.get("before"), after=row["expect"], sample=sample):
                    raise ValueError((label, engine, sample))
            tail = json.loads(result.splitlines()[-1])
            if tail["checked"] != len(cases) or tail["engine"] != engine:
                raise ValueError(tail)
        artifacts = {fmt: subprocess.check_output([compiler, *cmd, "--emit", fmt])
                     for fmt in ("sv", "v", "rtlil", "gates")}
        playback("readout", cases, artifacts, designs={"readout": (ports, out)})
    with TemporaryDirectory() as d:
        report = compare(Path(d), compiler, str(TOP), str(TOP), options)
    total = [report["structure"][side]["metrics"]["register_bits"] for side in ("old", "new")]
    if total != [1 + r*c*w + ports["request_cursor"], 2 + w]:
        raise ValueError(total)
    return dict(rows=r, cols=c, width=w, samples=len(cases), register_bits=total,
                synthesis=report["synthesis"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("jit", type=Path)
    options = parser.parse_args()
    results = [trial(options.compiler.resolve(), options.jit.resolve(), *shape)
               for shape in [(1,1,1), (2,3,4), (3,5,7)]]
    print(json.dumps(results, indent=2))
