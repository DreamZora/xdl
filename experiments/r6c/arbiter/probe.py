"""Can the real firmware distinguish round-robin from permanent CPU priority?"""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ...axi_lite.replay import simulation
from ...round1.monitor.__main__ import replay
from ...stage5.runner import edit
from ...stage7d.measure import digest, version
from ...stage8b.system import image_text
from .. import firmware, generate, system
from ..shared.__main__ import FAULTS, SOURCE
from ..shared.oracle import IMAGE, rows
from . import audit


def mutate(work):
    path = work / SOURCE.name
    if path.read_bytes() != SOURCE.read_bytes():
        raise ValueError("unexpected SharedRam source")
    old, new, *_ = FAULTS["cpu_priority"]
    path.write_text(edit(path.read_text(), old, new))
    return digest(path)


def standalone(work, compiler):
    """Positive control for exactly the same mutation used in the full designs."""
    (work / SOURCE.name).write_bytes(SOURCE.read_bytes())
    changed = mutate(work)
    (work / "data.hex").write_text(image_text(IMAGE))
    _, _, sample, pin, want, got = FAULTS["cpu_priority"]
    reference = list(rows())[:sample]
    cmd = [compiler, SOURCE.name, "--image", "DATA=data.hex"]
    actual = replay(work, cmd, reference, "interpreter")
    for i, ((_, post, pre), (_, after, before)) in enumerate(zip(actual, reference, strict=True), 1):
        if (i > 1 and pre != before) or (i < sample and post != after):
            raise ValueError(f"sample {i}: unexpected earlier difference")
    if (after[pin], post[pin]) != (want, got):
        raise ValueError(f"sample {sample} after.{pin}: missed CPU priority fault")
    return dict(mutant=changed, first=[sample, "after", pin, want, got])


def full(work, compiler, core, profile, changed):
    case = system.prepare(work, core, profile, compiler=compiler)
    cmd = [compiler, *case.args]
    baseline = simulation(work, cmd, "interpreter", case.rows)
    data = b"".join(post["probe_ram"].to_bytes(4, "little")
                    for _, post, _ in baseline[case.samples:])
    result = audit(baseline[:case.samples], profile, data)
    if result["dma"]["wins"]:
        raise ValueError("firmware now exercises DMA priority, revise the blind-spot test")
    if mutate(work) != changed:
        raise ValueError("unequal mutations")
    observed = simulation(work, cmd, "interpreter", case.rows)
    if observed != baseline:
        raise ValueError("an observable difference escaped the pin check")
    return dict(execution=case.samples, checked=len(observed), vectors=digest(work/"vectors.jsonl"),
                cpu_wins=result["cpu"]["wins"], dma_wins=result["dma"]["wins"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=system.DEFAULT)
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    compiler = args.compiler.resolve(strict=True)
    with TemporaryDirectory() as temp:
        positive = standalone(Path(temp), compiler)
    report = dict(compiler=digest(compiler), xdl=version(compiler, "--version"),
                  source=digest(SOURCE), standalone=positive, indistinguishable={})
    for core in generate.CORES:
        for profile in firmware.PROFILES:
            with TemporaryDirectory() as temp:
                data = full(Path(temp), compiler, core, profile, positive["mutant"])
                report["indistinguishable"][f"{core}/{profile}"] = data
    output = json.dumps(report, indent=2, sort_keys=True)
    if args.json:
        args.json.write_text(output+"\n")
    else:
        print(output)


if __name__ == "__main__":
    main()
