"""Verify the pinned source, trace, hardware, and sensitivity contracts offline."""

from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
import json

from xdl_tools.editor.syntax import TOKEN
from ..stage8a.tracking import FORMATS
from ..syntax.verify_rtl import ROOT
from .baseline import EXPRESSIONS
from .models import FAULTS, HERE, LEAVES, SPEC, digest, prepare

VARIANTS = {"cpu": ("explicit", "direct", "shared"), "dsp": ("explicit", "direct")}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def load(name):
    return json.loads((HERE / (name + ".json")).read_text())


def source(key, variant):
    """Count only modules that participate in a migration, including their ports."""
    sources = {Path(name).name: ROOT / name for name in SPEC[key].SOURCES}
    metrics = {}
    for stem in LEAVES[key]:
        file = stem + ".xdl"
        if variant != "explicit":
            new = "Shared.xdl" if variant == "shared" and stem == "Alu32" else file
            sources[file] = HERE / key / new
        tokens = Counter()
        lines = 0
        for line in sources[file].read_text().splitlines():
            words = [t for t in TOKEN.findall(line) if not t.startswith("//")]
            tokens.update(words)
            lines += int(bool(words))
        metrics[stem] = dict(lines=lines, tokens=sum(tokens.values()),
                             operators={k: tokens[k] for k in (*EXPRESSIONS, "cat", "slice", "bit_at")})
    return {k: digest(p.read_bytes()) for k, p in sources.items()}, metrics


def hardware(group, original, samples, fault):
    mapping = group["mapping"]
    for field in ("state_bits", "registers", "children"):
        require(mapping[field] == original["mapping"][field], f"changed {field}")
    require(set(group["outputs"]) == set(FORMATS), "missing format")
    for fmt, output in group["outputs"].items():
        hist = output["histogram"]
        require(output["raw"] == output["mapped"] == samples, "incomplete replay")
        require(output["bytes"] > 0 and len(output["sha256"]) == 64, "missing output")
        require(mapping["locations"][fmt] > 0, "missing source locations")
        ff = sum(n for cell, n in hist.items() if "DFF" in cell)
        require(ff == output["flops"] and ff - mapping["state_bits"] == output["state_minus_estimate"],
                "inconsistent flop count")
        require(output["latches"] == 0 and not any("LATCH" in cell for cell in hist), "new latch")
        require(sum(hist.values()) == ff + output["comb_cells"] and output["comb_levels"] > 0,
                "inconsistent combinational cost")
        if not fault:
            require(output["flops"] == original["outputs"][fmt]["flops"], "changed mapped state")
        else:
            require(output["sha256"] != original["outputs"][fmt]["sha256"], "unchanged mutant")


def verify(report):
    baseline, prior = load("baseline"), load("prior")
    require(set(report["probes"]) == set(EXPRESSIONS), "missing operator probe")
    for op, expr in EXPRESSIONS.items():
        rejected = baseline["rejects"][op]
        require(expr in rejected["source"] and f"arity: {op}/2" in rejected["error"], "old probe")
        require(report["probes"][op]["samples"] == 256 * 8, "incomplete operator probe")
    for key, variants in VARIANTS.items():
        expected = baseline[key]["reference"]
        require(set(report[key]) == set(variants), "incomplete migrations")
        for variant in variants:
            current = report[key][variant]
            sources, metrics = source(key, variant)
            require(sources == current["mapping"]["sources"] and metrics == current["source"],
                    "stale source or metrics")
            if variant == "explicit":
                require(sources == expected["sources"], "changed original")
                for stage, name in ((current, "explicit"), (current["fault"], "bad")):
                    require(prior[key][name] == {k: stage[k] for k in ("mapping", "outputs")},
                            "old and new compilers disagree on the explicit circuit")
            else:
                for op in EXPRESSIONS:
                    require(any(x["operators"][op] for x in metrics.values()), f"missing {op}")
                require(current["equivalent"] == [n for n in LEAVES[key] if n != "Cordic"],
                        "missing SV equivalence proof")
            for field in ("samples", "vectors_sha256"):
                require(current["sim"][field] == expected[field] == baseline[key]["model"][field],
                        "different model trace")
            if key == "cpu":
                require(current["parts"] == expected["parts"], "changed parts")
            fault = current["fault"]
            n = FAULTS[key][0]
            require(list(FAULTS[key]) == fault["sim"]["first_difference"] ==
                    expected["fault"]["first_difference"], "lost sensitivity")
            with TemporaryDirectory() as tmp:
                work = Path(tmp) / "fault"
                prepare(work, None, key, variant, True)
                mutated = {p.name: digest(p.read_bytes()) for p in work.glob("*.xdl")}
            require(fault["mapping"]["sources"] == mutated != sources, "incorrect faulty source")
            hardware(current, prior[key]["explicit"], expected["samples"], False)
            hardware(fault, current, n, True)
