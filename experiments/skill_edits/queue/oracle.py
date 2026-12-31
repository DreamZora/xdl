"""Check the two delivery streams against independent one-entry recipient queues."""
from itertools import product
import json
from pathlib import Path
import subprocess

HERE = Path(__file__).resolve().parent
TAKE = "multicast.ctrl.take"


def stimulus(width):
    top = 1 << (width - 1)
    full = (1 << width) - 1
    # Set up each outstanding recipient set, then try every request, consumer
    # combination and reset value. Retry a stalled request and drain both ports.
    for old, valid, new, readers, reset in product(range(4), range(2), range(4), range(4), range(2)):
        yield 1, 0, 0, 0, 0
        yield 0, 1, old, full, 0
        yield reset, valid, new, 0, readers
        retry = valid and not reset and (old & ~readers) != 0
        yield 0, int(retry), new, 0, 3
        yield 0, 0, 3, full, 3

    # Successive replacements and a long unilateral stall with a queued zero mask.
    yield 0, 1, 3, top, 3
    for index in range(24):
        yield 0, 1, 1 + index % 3, (top ^ index) & full, 3
    for index in range(12):
        yield 0, 1, 0, full, index % 2
    yield 0, 1, 0, full, 2
    yield 0, 1, 1, top, 1
    yield 0, 1, 2, full, 1
    yield 0, 0, 0, 0, 3


def vectors(width):
    inbox = {"a": [], "b": []}
    for index, (rst, valid, mask, word, readers) in enumerate(stimulus(width)):
        ready = {"a": readers & 1, "b": readers >> 1}
        inputs = dict(rst=rst, valid=valid, mask=mask, data=word,
                      a_ready=ready["a"], b_ready=ready["b"])

        def observe():
            free = int(all(not inbox[p] or ready[p] for p in inbox))
            result = {"ready": free, TAKE: valid & free}
            for p, queue in inbox.items():
                result[p + "_valid"] = int(bool(queue))
                result[p + "_data"] = queue[0] if queue else 0
            return result

        row = {"inputs": inputs}
        if index:
            row["before"] = observe()
        if rst:
            for queue in inbox.values():
                queue.clear()
        else:
            for p, queue in inbox.items():
                if queue and ready[p]:
                    queue.pop()
            if valid and not any(inbox.values()):
                if mask & 1:
                    inbox["a"].append(word)
                if mask & 2:
                    inbox["b"].append(word)
        row["expect"] = observe()
        yield json.dumps(row, separators=(",", ":")) + "\n"


def score(exe, task, work, *, orc=False, hardware=False):
    if task != "edit":
        raise ValueError(f"unknown task {task}")

    def run(*args, stdin=None):
        result = subprocess.run([exe, *args], cwd=work, input=stdin, text=True,
                                capture_output=True, timeout=60)
        if result.returncode:
            raise AssertionError(result.stderr.strip() or result.stdout.strip())
        return result.stdout

    def signature(source):
        data = json.loads(run(source, "--emit", "signature"))
        return (data["module"], data["parameters"],
                {kind: {name: port["type"] for name, port in data[kind].items()}
                 for kind in ("inputs", "outputs")})

    if signature("dispatch.xum") != signature(HERE / "project" / "dispatch.xum"):
        raise AssertionError("changed dispatch interface")
    top = "multicast.xum"
    libs = ["--lib", "dispatch.xum"]
    run("wiring", "check", HERE / "edit" / "wiring.json", top, *libs)
    engines = ["interpreter", "orc"] if orc else ["interpreter"]
    checks = []
    for width in (8, 1, 65):
        params = [] if width == 8 else ["-P", f"W={width}"]
        metrics = json.loads(run("diff", top, top, "--json", *libs, *params))["new"]["metrics"]
        extras = {k: v for k, v in metrics.items() if k.endswith("_bits") and k != "register_bits" and v}
        if extras or metrics["register_bits"] > width + 2 or metrics["instances"] != 1:
            raise AssertionError(f"W={width} unexpected hardware: {metrics}")
        trace = "".join(vectors(width))
        count = trace.count("\n")
        for engine in engines:
            output = run(top, *libs, *params, "--sim", "-", "--probe", TAKE,
                         "--engine", engine, "--batch-size", "128", stdin=trace)
            summary = json.loads(output.splitlines()[-1])
            if (summary["status"] != "ok" or summary["engine"] != engine
                    or summary["samples"] != count or summary["checked"] != count):
                raise AssertionError(f"W={width} {engine}: incomplete verification: {summary}")
        checks.append(dict(W=width, samples=count, register_bits=metrics["register_bits"],
                           comb_depth=metrics["comb_depth"]))
    return {"engines": engines, "cases": checks}
