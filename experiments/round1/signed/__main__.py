"""Rebuild one arithmetic block at a time and replay the public corpus."""
from argparse import ArgumentParser
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from . import ROOT, check, fragments
from .quant import fir_fragments, fixed_variant
from ...baselines import fixed
from ...baselines.runner import execute, interface
from ...stage7d.measure import digest, version
from ...stage7a.runner import invoke
from ...stage5.runner import edit


def experiment(binaries):
    rows, _ = fixed.suite()
    repo = Path(__file__).resolve().parents[3]
    baseline = json.loads((repo / "docs/measurements/fixed.json").read_text())
    report = dict(signed=check(fragments()), quantize=check(fir_fragments()),
                  samples=len(rows), paths=len(binaries)+8,
                  tools=[version("iverilog", "-V"), version("yosys", "-V")],
                  engines={k: digest(p) for k, p in binaries.items()})
    with TemporaryDirectory() as tmp:
        top = Path(tmp) / "FixedPipe.xdl"
        spec = SimpleNamespace(SOURCES=(top, ROOT / fixed.SOURCES[1]), INPUTS=fixed.INPUTS,
                               OUTPUTS=fixed.OUTPUTS, GRAPH=fixed.GRAPH)
        case = interface(spec, rows)
        failures = {
            "nearest": ("(rem == 64) & bit_at(whole, 0)", "rem == 64", "half_up"),
            "saturate": ("fits ? slice(rounded, 7, 0) : bit_at(rounded, 9) ? ((slice(rounded, 7, 0) & 0) | 128) : 127",
                         "slice(rounded, 7, 0)", "high_wrap"),
        }
        # Preserve the first failed transfer from a typed output to a local binding.
        top.write_text(edit(fixed_variant("saturate"), "((slice(rounded, 7, 0) & 0) | 128)", "128"))
        rejected = invoke(Path(tmp), [binaries["interpreter"], top.name, "--lib", ROOT / fixed.SOURCES[1]],
                          "--emit", "ir")
        if rejected.returncode != 1 or not rejected.stderr.startswith("FixedPipe.xdl:39:72: E_TYPE:"):
            raise ValueError(f"untyped inner operands: {rejected.stderr!r}")
        report["untyped"] = rejected.stderr.strip()
        for name in ("baseline", *failures):
            source = ((ROOT / fixed.SOURCES[0]).read_text() if name == "baseline"
                      else fixed_variant(name))
            top.write_text(source)
            result = execute(spec, case, binaries, False)
            if (result["vectors_sha256"] != baseline["design"]["vectors_sha256"] or
                    result["mapping"]["state_bits"] != 86 or
                    any(item["flops"] != 86 for item in result["hardware"].values())):
                raise ValueError(f"{name}: changed stimulus or state")
            if name == "baseline" and result != baseline["design"]:
                raise ValueError("baseline differs from the frozen project")
            report[name] = dict(design=result, lines=len(source.splitlines()))
            if name != "baseline":
                old, new, fault = failures[name]
                spec.FAULTS = {fault: (top.name, old, new, fixed.FAULTS[fault][-1])}
                report[name][fault] = execute(spec, case, binaries, False, fault)
    return report


def main():
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", required=True, type=Path)
    cli.add_argument("--orc", type=Path)
    binaries = vars(cli.parse_args())
    commands = {"interpreter": binaries["compiler"].resolve(strict=True)}
    if binaries["orc"]:
        commands["orc"] = binaries["orc"].resolve(strict=True)
    print(json.dumps(experiment(commands), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
