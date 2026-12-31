"""Rebuild and replay the two-domain MCU plus the independently checked control target."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from . import generate, peripheral, switch, system


def run(compiler, jit, work):
    cases, observations = {}, {}
    for label, mode, shifted in [("handoff", "handoff", False), ("off", "off", False),
                                  ("paused", "handoff", True)]:
        folder = work / label
        args = generate.materialize(folder, mode=mode, debug=True)
        manifest = (folder / "project.json").read_bytes()
        with (folder / "events.jsonl").open("w") as record:
            capture = system.capture(compiler, folder, args, shifted=shifted, record=record)
        report = system.inspect(capture, mode, shifted=shifted)
        report["manifest"] = sha256(manifest).hexdigest()
        observations[label] = report
        if not shifted:
            cases[mode] = folder
    full = observations["handoff"]
    if observations["paused"]["firmware"] != full["firmware"]:
        raise ValueError("a stopped UART changed the CPU or DMA schedule before the FIFO was full")
    if len({v["memory"]["ram_sha256"] for v in observations.values()}) != 1:
        raise ValueError("final RAM changed across configurations")
    reference = json.loads(Path(__file__).with_name("hardware").joinpath("results.json").read_bytes())
    if full["pins"] != reference["observed"]:
        raise ValueError("external GPIO/UART trace differs from the pin-only hardware replay")
    return dict(version=1, cases=observations, control=peripheral.check(compiler, cases["handoff"]),
                engines=switch.engines(compiler, jit, folder, args),
                edits=switch.replay(compiler, work / "session", cases))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--orc", type=Path)
    parser.add_argument("--save", type=Path)
    parser.add_argument("--verify", action="store_true")
    options = parser.parse_args()
    if options.verify and options.orc is None:
        parser.error("--verify requires the ORC build to reproduce the unsupported-engine check")
    with TemporaryDirectory(prefix="xumi-r8-") as work:
        report = run(options.compiler.resolve(), options.orc.resolve() if options.orc else None, Path(work))
    data = json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    if options.verify and data != Path(__file__).with_name("results.json").read_text():
        raise ValueError("the current run differs from the R8 archive")
    if options.save:
        options.save.write_text(data)
    for name, case in report["cases"].items():
        print(name, case["firmware"]["retired_to_result"], "retired, UART", case["uart"]["bytes_hex"])
    print("clock and configuration checks", len(report["edits"]), "requests")


if __name__ == "__main__":
    main()
