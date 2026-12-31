"""Independent edge model for the phase recorder; no vector files are read."""
from itertools import product
import json
from pathlib import Path
from random import Random
import subprocess

HERE = Path(__file__).resolve().parent
TOP = "phase_log.xum"
LIBS = ("phase_pair.xum", "phase_history.xum")


def stimuli(width):
    largest = (1 << width) - 1
    msb = 1 << (width - 1)
    rng = Random(17239 + width)
    # Force rollover in both directions and exercise capture on partially written swaps.
    yield (1, 1, 1, 1, largest, 0, 1, 1)
    yield (0, 1, 1, 0, largest, 0, 1, 0)
    yield (0, 1, 0, 1, 0, msb, 1, 0)
    yield (0, 0, 1, 1, 0, msb, 1, 0)
    yield (0, 0, 0, 1, largest, 1, 0, 0)
    yield (0, 1, 0, 0, 1, largest, 1, 1)
    # Visit every control word with unequal and equal data as well as random full-width data.
    for a, b in [(0, 0), (0, largest), (largest, 0), (msb, msb)]:
        controls = list(product((0, 1), repeat=6))
        rng.shuffle(controls)
        for reset, wa, wb, swap, capture, flush in controls:
            yield reset, wa, wb, swap, a, b, capture, flush
    for cycle in range(256):
        yield (int(cycle in (28, 177)), rng.randrange(2), rng.randrange(2), rng.randrange(2),
               rng.getrandbits(width), rng.getrandbits(width), rng.randrange(2), int(rng.randrange(8) == 0))


def reference(width):
    radix = 1 << width

    def encode(pair):
        a, b = pair
        return (a * radix + (b - a) % radix) * radix + b

    active = (0, 0)
    snapshots = [(0, 0), (0, 0)]
    names = "rst write_a write_b swap a b capture flush".split()
    before = None
    for row in stimuli(width):
        reset, wa, wb, swap, a, b, capture, flush = row
        if reset:
            active = (0, 0)
            snapshots = [(0, 0), (0, 0)]
        else:
            if flush:
                snapshots = [(0, 0), (0, 0)]
            elif capture:
                snapshots = [active, snapshots[0]]
            left, right = reversed(active) if swap else active
            active = (a if wa else left, b if wb else right)
        after = dict(live=encode(active), recent=encode(snapshots[0]), prior=encode(snapshots[1]))
        yield dict(zip(names, row)), before, after
        before = after


def score(exe, task, work, *, orc=False, hardware=False):
    if task != "edit":
        raise ValueError(task)
    work = Path(work)
    engine = "orc" if orc else "interpreter"
    design = [TOP, "--lib", LIBS[0], "--lib", LIBS[1]]

    def run(*args, data=None):
        result = subprocess.run([exe, *args], input=data, cwd=work, text=True,
                                capture_output=True, timeout=60)
        if result.returncode:
            raise ValueError(result.stderr.strip() or result.stdout[-512:])
        return result.stdout

    if (work / TOP).read_bytes() != (HERE / "project" / TOP).read_bytes():
        raise ValueError(f"{TOP} must stay unchanged")
    run("wiring", "check", HERE / task / "wiring.json", *design)
    for name in LIBS:
        sig = json.loads(run(name, "--emit", "signature"))
        if sig["parameters"].get("W") != 8:
            raise ValueError(f"{name}: W must default to 8")

    cases = []
    for width in (8, 1, 13, 65):
        args = design if width == 8 else [*design, "-P", f"W={width}"]
        estimate = json.loads(run("resources", *args))["estimate"]
        bits = estimate["register_bits"]
        if bits != estimate["state_bits"] or bits > 6 * width:
            raise AssertionError(f"W={width}: {bits} register bits, {estimate['state_bits']} total "
                                 f"state bits; require registers only and <= {6 * width} bits")

        vectors = list(reference(width))
        stream = "".join(json.dumps({"inputs": d}) + "\n" for d, _, _ in vectors)
        lines = run(*args, "--engine", engine, "--sim", "-", data=stream).splitlines()
        report = json.loads(lines.pop())
        if (report["engine"] != engine or report["status"] != "ok"
                or len(lines) != report["samples"] or len(lines) != len(vectors)):
            raise ValueError(f"W={width}: {report}")
        for number, (line, (inputs, before, after)) in enumerate(zip(lines, vectors), 1):
            actual = json.loads(line)
            for edge, expected in (("before", before), ("after", after)):
                if expected is not None and actual[edge] != expected:
                    raise AssertionError(f"W={width} sample {number} {edge}, inputs={inputs}: "
                                         f"expected {expected}, observed {actual[edge]}")
        cases.append(dict(W=width, samples=len(vectors), register_bits=bits))

    return dict(engine=engine, cases=cases, samples=sum(c["samples"] for c in cases))
