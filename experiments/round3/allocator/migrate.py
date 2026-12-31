"""Recheck the frozen inputs and exercise the corresponding live selectors."""
import json
from hashlib import sha256
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from ...evidence import read_bytes
from ...round2.banks import Group, Index
from ...round2.layout import Plan, View, pack
from ...round2.resources.report import collect
from ...round2.resources.runner import compare, EMIT
from ...round2.known.observe import references, observe
from ...conv.edits.session import session
from ...stage8b.simulation.trace import stimuli
from . import SOURCE, Case
from .oracle import rows

FROZEN = "217f01f3c012c75eddc6501f059434628860239916d16f02e808df733fd1044f"
FIRST = "7b5c310cf892081f06f5dd67747c54a9a835914ba3125bf2b03831df5323a152"
TASK = "11bfb5da4c35d7d028a88ec6afae3fcec2082237bfb8e70785789e4447079039"
MESSAGE = dict(version=1, top=SOURCE.name, emit=EMIT)
PARTS = (("a", 4), ("b", 3))


def freeze():
    # Check the original submission against the registered candidates, not
    # against later tools trained on a different naming convention.
    paths = ["experiments/round2/" + x for x in ("layout", "banks", "resources", "known")]
    paths.append("experiments/round1/indices/layout.py")
    subprocess.run(["git", "diff", "--exit-code", FROZEN, FIRST, "--", *paths], check=True)
    folder = "experiments/round3/allocator/"
    subprocess.run(["git", "diff", "--exit-code", TASK, FIRST, "--",
                    *(folder + p for p in ("Allocator.xdl", "oracle.py", "__init__.py"))], check=True)
    if SOURCE.read_bytes() != read_bytes(TASK, folder+"Allocator.xdl"):
        raise ValueError("allocator input differs from the original")
    if (SOURCE.parent/"first.json").read_bytes() != read_bytes(FIRST, folder+"first.json"):
        raise ValueError("first migration result changed")


def expand():
    # Retain explicit request/retire semantics and physical storage. Replace
    # only four runtime selectors, seven updates, and two packing expressions.
    lines = SOURCE.read_text().splitlines(keepends=True)
    origins = {}

    def row(key, expr, coordinate):
        prefix = "        " + key + " = "
        index, = (i for i, s in enumerate(lines) if s.startswith(prefix))
        origins[key] = [index + 1, *coordinate]
        lines[index] = prefix + expr + "\n"

    for name, count in PARTS:
        view = View(name, (count,), 1, "lsb")
        entries = [view.at(i) for i in range(count)]
        slot, old = "slot_" + name, "r" + name
        for key, index in (("used_", slot), ("was_", old)):
            choice = Index(index, 2).chain(entries, default=None if count == 4 else "0")
            row("let " + key + name, " ".join(choice), (name, index))
        for i, bit in enumerate(entries):
            row(f"let {name}{i}", f"(get_{name} & ({slot} == {i})) | "
                f"({bit} & !(drop_{name} & ({old} == {i})))", (name, i))
        row("next " + name, pack([name + str(i) for i in range(count)]), (name, "pack"))
    result = "".join(lines)
    if result.encode() != SOURCE.read_bytes():
        raise ValueError("fragment expansion changed the explicit design")
    return result, origins


def try_call(fn):
    try:
        return fn()
    except (KeyError, ValueError, RuntimeError, subprocess.CalledProcessError) as exc:
        return dict(error=type(exc).__name__, message=str(exc))


def probe(binary):
    freeze()
    result = dict(frozen=FROZEN, task="11bfb5da4c35", compiler=sha256(binary.read_bytes()).hexdigest())
    # Neither the archived name nor its new spelling is in the frozen selector.
    result["plan"] = try_call(lambda: Plan("Allocator.xdl").expand())
    if try_call(lambda: Plan(SOURCE.name).expand()) != dict(error="KeyError", message=repr(SOURCE.name)):
        raise ValueError("unexpected allocator selector result")
    result["unequal"] = try_call(lambda: Group((4, 3), "chain").source())
    result["uniform_leaf"] = Group(2, "chain").topology
    result["fragments"] = try_call(lambda: expand()[1])
    vector = list(rows())
    result["samples"] = len(vector)
    result["rows_sha256"] = sha256(json.dumps(vector, sort_keys=True).encode()).hexdigest()
    with TemporaryDirectory(prefix="xumi-holdout-") as tmp:
        work = Path(tmp)
        files = {SOURCE.name: SOURCE.read_text()}
        (work / SOURCE.name).write_text(files[SOURCE.name])
        (work / "events.jsonl").write_text(stimuli(vector))

        def estimate():
            with session(work, binary) as warm:
                art = compare(work, binary, warm, MESSAGE, {Case.top})
            return collect(art, files, {}, {})[1]["estimate"]

        def masked():
            cmd = [binary, SOURCE.name, "--events", "events.jsonl", "--known-bits"]
            p = subprocess.run(cmd, cwd=work, text=True, capture_output=True, timeout=30)
            if p.returncode:
                raise RuntimeError(p.stderr)
            widths = Case.ports[1]
            return observe(p.stdout, references(vector, widths), widths, True)

        result["observation_first_difference"] = try_call(masked)
        result["resources"] = try_call(estimate)
    return result


if __name__ == "__main__":
    print(json.dumps(probe(Path("target/release/xumi").resolve()), indent=2, sort_keys=True))
