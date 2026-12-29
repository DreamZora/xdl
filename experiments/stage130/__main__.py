"""Cross-check a sliced, patched row and an ordinary-library reduction tree."""
import argparse
import json
from pathlib import Path
from random import Random
from shutil import copyfile, copytree
from tempfile import TemporaryDirectory

from experiments.iteration.standalone import isolated_run
from experiments.stage78lang.replay import bench, call, interpreter, require, word
from experiments.stage92.mask.replay import FORMATS, gate_cost, simulate

HERE = Path(__file__).resolve().parent
POINTS = [(1, 1), (2, 3), (3, 4), (4, 1), (5, 7), (9, 8), (3, 65)]


def exercise(work, exe, n, w):
    addr = max(1, (n - 1).bit_length())
    width = w + (n - 1).bit_length()
    inputs = dict(samples=2*n*w, repair=w, column=addr)
    outputs = dict(total=width)
    cmd = [exe, HERE / "row_sum.xdl", "--library-root", HERE / "lib", "-P", f"N={n}", "-P", f"W={w}"]
    graph = json.loads(call(work, *cmd, "--emit", "ir"))["definitions"]
    tree = graph[graph["row_sum"]["instances"]["tree"]["definition"]]
    require(sum(node["op"] == "+&" for node in tree["nodes"]) == n-1, (n, w))
    require(tree["signature"]["inputs"]["terms"]["layout"]["shape"] == [n], n)

    # Fill the ignored row as well; some address codes cannot select a cell.
    rng = Random(130)
    limit = (1 << w) - 1
    vectors = []
    for column in range(1 << addr):
        for i in range(18):
            values = [rng.getrandbits(w) for _ in range(n)]
            previous = rng.getrandbits(n*w)
            replacement = rng.getrandbits(w)
            if i < 2:
                replacement = limit
                values = [limit * i] * n
            samples = previous | sum(x << ((j+n)*w) for j, x in enumerate(values))
            if column < n:
                values[column] = replacement
            row = dict(samples=samples, repair=replacement, column=column)
            vectors.append((row, word(sum(values), width)))
    got = interpreter(work, cmd, outputs, vectors)
    for i, ((_, want), actual) in enumerate(zip(vectors, got, strict=True), 1):
        require(actual["total"] == want, (n, w, "interpreter", i, want, actual))

    (work / "bench.v").write_text(bench(inputs, outputs, "row_sum", len(vectors)))
    (work / "rows.txt").write_text("".join(
        "".join(word(row[pin], size) for pin, size in inputs.items()) + "\n" for row, _ in vectors))
    costs = {}
    for fmt in FORMATS:
        cost, sources = gate_cost(work, cmd, "row_sum", fmt, inputs, outputs)
        require(cost["flops"] == 0, cost)
        costs[fmt] = cost
        for src in sources:
            actual = simulate(work, src, "row_sum")
            for i, ((_, want), answer) in enumerate(zip(vectors, actual, strict=True), 1):
                require(want == answer, (n, w, fmt, src, i, want, answer))
    return dict(n=n, w=w, samples=len(vectors), logic=costs)


def isolated(exe):
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        copytree(HERE / "lib", root / "lib")
        copytree(HERE / "public/typed", root / "typed")
        copyfile(HERE / "row_sum.xdl", root / "row_sum.xdl")
        run = isolated_run(root, exe)
        bank = ("typed/bank.xdl", "--lib", "typed/patch.xdl")
        window = ("typed/window.xdl",)
        tree = ("row_sum.xdl", "--library-root", "lib")
        trace = [
            (bank, [dict(rst=1, ai=0, a=3, bi=0, b=9, rd=0),
                    dict(rst=0, ai=0, a=3, bi=0, b=9, rd=0)],
             [dict(locked=0, value=0, snapshot=0), dict(locked=1, value=1, snapshot=9)]),
            (window, [dict(first=1, middle=2, last=3, repair=4)],
             [dict(columns=1073742625, crop=64, stripe=0)]),
            (tree, [dict(samples=6636321, repair=9, column=i) for i in (1, 3)],
             [dict(total=19), dict(total=15)]),
        ]
        path = root / "typed/patch.xdl"
        source = path.read_text()
        path.write_text(source.replace("bi, b)", "3, b)"))
        run(*bank, "--emit", "sv", error="E_RANGE")
        path.write_text(source)
        run("row_sum.xdl", "--emit", "ir", error="trial.arrays")
        for cmd, rows, results in trace:
            stream = "".join(json.dumps(dict(inputs=row)) + "\n" for row in rows)
            data = run(*cmd, "--sim", "-", data=stream.encode())
            log = [json.loads(line) for line in data.splitlines()]
            require(log.pop()["status"] == "ok" and [r["after"] for r in log] == results, data)
            for fmt in FORMATS:
                text = run(*cmd, "--emit", fmt)
                normal = call(root, exe, *cmd, "--emit", fmt).encode()
                require(text == normal, (cmd, fmt, "isolated output differs"))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("compiler", type=Path)
    exe = cli.parse_args().compiler.resolve(strict=True)
    with TemporaryDirectory() as tmp:
        points = [exercise(Path(tmp), exe, n, w) for n, w in POINTS]
    isolated(exe)
    print(json.dumps(dict(points=points, isolated="passed"), indent=2))
