"""Time a live Capture workspace. Include all diagnostics and the client's checks."""
import argparse
from hashlib import sha256
import json
from math import ceil
import os
from pathlib import Path
import shutil
from statistics import median
import sys
from time import perf_counter_ns

from xumi_tools.coverage import require
from ..editor.test_server import LspClient
from ..stage86projects import IMAGE, LEAF, WORKSPACE

ROUNDS = 101
STEPS = ("leaf_error", "leaf_repair", "image_error", "image_repair")


def sample(compiler, cpu):
    os.sched_setaffinity(0, {cpu})
    client = LspClient()
    client.setUp()
    try:
        root = client.root
        shutil.copytree(WORKSPACE, root, dirs_exist_ok=True)
        paths = [root / name for name in ("Capture.xum", LEAF, IMAGE)]
        top, leaf, image = [p.as_uri() for p in paths]
        original = {p.as_uri(): p.read_text() for p in paths}
        bad = {leaf: original[leaf].replace(">= limit", ">= missing"),
               image: original[image].replace("20", "zz")}
        versions = {}
        client.start("--project", root / "xumi.toml", compiler=compiler)
        for uri, text in original.items():
            client.open(uri, text)
            versions[uri] = 1
            for src in sorted(versions):
                client.assertEqual(client.diagnostics(src, versions[src]), [])

        samples = []
        load = os.getloadavg()[0]
        for _ in range(ROUNDS):
            for step in STEPS:
                uri = leaf if step.startswith("leaf") else image
                versions[uri] += 1
                error = step.endswith("_error")
                text = bad[uri] if error else original[uri]
                start = perf_counter_ns()
                client.change(uri, versions[uri], dict(text=text))
                for src in sorted(versions):
                    issues = client.diagnostics(src, versions[src])
                    if src != uri or not error:
                        client.assertEqual(issues, [])
                        continue
                    issue, = issues
                    code, inst = (("E_NAME", "Capture.filter.compare") if uri == leaf
                                  else ("E_IMAGE", "Capture.filter"))
                    client.assertEqual((issue["code"], issue["data"]["instance"]), (code, inst))
                samples.append([step, perf_counter_ns() - start])
        status = Path(f"/proc/{client.proc.pid}/status").read_text().splitlines()
        peak = int(next(line for line in status if line.startswith("VmHWM:")).split()[1])
        client.shutdown()
        for p in paths:
            client.assertEqual(p.read_text(), original[p.as_uri()])
        return dict(cpu=cpu, load=[load, os.getloadavg()[0]], python=sys.version.split()[0],
                    program=sha256(compiler.read_bytes()).hexdigest(), editor_peak_kib=peak,
                    editor=sha256(Path("xumi_tools/editor/diagnostics.py").read_bytes()).hexdigest(),
                    samples_ns=samples)
    finally:
        client.doCleanups()


def summary(data):
    rows = data["samples_ns"]
    require([key for key, _ in rows] == list(STEPS) * ROUNDS, "incomplete or reordered edits")
    require(all(type(n) is int and n > 0 for _, n in rows), "invalid elapsed time")
    result = {}
    for step in STEPS:
        times = sorted(n for k, n in rows if k == step)
        result[step] = [median(times), times[ceil(.95 * len(times)) - 1]]
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--cpu", type=int, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("use a fresh output file")
    data = sample(args.compiler.resolve(strict=True), args.cpu)
    data["p50_p95_ns"] = summary(data)
    with args.output.open("x") as handle:
        json.dump(data, handle, separators=(",", ":"))
        handle.write("\n")
    print(data["p50_p95_ns"], data["load"], data["editor_peak_kib"])
