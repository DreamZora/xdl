"""Compare static layout snippets to the frozen programs and artifact digests."""
import argparse
from hashlib import sha256
import inspect
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from ...conv import oracle, project, runner
from ...stage7a.runner import invoke, success
from ...stage7d.measure import digest, version
from ...stage8b.simulation.trace import implicit, samples
from ...stage8b.system import endpoints
from ...window.oracle import Case, model, stimuli
from . import ROOT, tile, window, scratch
from .hardware import check_mapping, inspect as inspect_memory


def build(work, binary, factory, quick):
    plan = factory()
    owner = plan.path.stem
    cmd = [binary, plan.path.name]
    initial = None
    if factory is tile:
        cmd = project.materialize(work, binary)
        archive = ROOT / "experiments/conv/results.json"
        baseline = json.loads(archive.read_bytes())["hardware"]
    elif factory is window:
        archive = ROOT / "experiments/window/results.json"
        baseline = json.loads(archive.read_bytes())["designs"]["7x9x8"]["hardware"]
    else:
        archive = ROOT / "docs/measurements/storage-system.json"
        old = json.loads(archive.read_bytes())["endpoints"]["ScratchRam"]["targets"]
        baseline = {k: dict(sha256=v) for k, v in old.items()}
        image = endpoints.image_text(endpoints.INITIAL)
        initial = [int(v, 16) for v in image.splitlines()]
        (work / "init.hex").write_text(image)
        cmd.extend(("--image", "DATA=init.hex"))

    text = plan.expand()
    (work / plan.path.name).write_bytes(text)
    mapping = json.loads(success(invoke(work, cmd, "--emit", "netmap")))
    memories = mapping["definitions"][owner]["memories"]
    check_mapping(plan, memories)
    targets = {}
    for target in ("sv", "v", "rtlil", "gates"):
        expected = baseline[target]
        if mapping["outputs"][target]["sha256"] != expected["sha256"]:
            raise ValueError(f"{owner}: changed {target} hash")
        targets[target] = dict(sha256=expected["sha256"])
        if not quick:
            code = success(invoke(work, cmd, "--emit", target))
            if sha256(code.encode()).hexdigest() != expected["sha256"]:
                raise ValueError(f"{owner}: output changed after netmap")
            count = inspect_memory(work, mapping["top"], owner, memories, initial, code, target)
            if "mapped" in expected and expected["mapped"] != count:
                raise ValueError(f"{owner}: different mapped cells {count}")
            targets[target]["mapped"] = count

    if factory is tile:
        rows, _ = oracle.corpus(quick)
        _, error = runner.simulate(work, cmd, rows)
        if error:
            raise ValueError(error)
    elif factory is window:
        case = Case()
        rows = list(model(case, stimuli(case)))
        (work / "vectors.jsonl").write_text(samples(rows))
        out = success(invoke(work, cmd, "--sim", "vectors.jsonl"))
        implicit(rows, case.ports[1], out)
    else:
        rows = endpoints.suite(False)
        (work / "vectors.jsonl").write_text(endpoints.vectors_text(SimpleNamespace(vectors=rows)))
        endpoints.simulation(work, cmd, "interpreter", rows)

    bits = sum(m["depth"] * m["width"] for m in memories.values())
    return dict(frozen_sha256=plan.digest, expanded_sha256=sha256(text).hexdigest(),
                template_lines=len(inspect.getsourcelines(factory)[0]), origins=plan.origins,
                generated_lines=len(plan.lines), generated_bytes=sum(map(len, plan.lines.values())),
                original_bytes=len(text), original_lines=len(text.splitlines()),
                banks=plan.banks, memory_bits=bits, interpreter_samples=len(rows),
                archive=str(archive.relative_to(ROOT)), targets=targets)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    cli.add_argument("--quick", action="store_true", help="first Conv layer, no Yosys")
    cli.add_argument("--json", type=Path)
    args = cli.parse_args()
    binary = args.compiler.resolve(strict=True)
    report = dict(xumi=digest(binary), quick=args.quick, designs={},
                  yosys=None if args.quick else version("yosys", "-V"))
    for factory in (tile, window, scratch):
        with TemporaryDirectory(prefix="xumi-layout-") as tmp:
            name = factory().path.stem
            result = build(Path(tmp), binary, factory, args.quick)
            report["designs"][name] = result
            print(name, result["generated_lines"], "lines,", result["interpreter_samples"],
                  "samples, four hashes and", len(result["banks"]), "banks checked", flush=True)
    if digest(binary) != report["xumi"]:
        raise ValueError("compiler changed during replay")
    if args.json:
        args.json.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
