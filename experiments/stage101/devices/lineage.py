"""Count exact source annotations that survive the three actual synthesis flows."""
import argparse
from collections import Counter
import json
from pathlib import Path

from xumi_tools.coverage import require
from .boot import INPUTS
from .memory import FORMATS, REFERENCE, TOPS, load


def signals(netmap, fmt, filename):
    """Flatten only the checked instance tree; don't match similarly spelled nets."""
    for path, unit in netmap["paths"].items():
        stem = path.removeprefix(netmap["top"]).lstrip(".")
        definition = netmap["definitions"][unit]
        for signal in definition["signals"].values():
            out = signal[fmt]
            name = ".".join(part for part in (stem, out["name"]) if part)
            if fmt in ("sv", "v"):
                file, span = filename, out
            else:
                file, span = definition["source"], signal["source"]
            at = f"{file}:{span['line']}.{span['column']}-{span['line']}.{span['end_column']}"
            yield name, signal["msb"] - signal["lsb"] + 1, at


def trace(module, entries, split):
    nets = module["netnames"]
    result = Counter()
    for key, width, source in entries:
        if split and width > 1:
            parts = [nets.get(f"{key}[{i}]") for i in range(width)]
            bits = 1
        else:
            parts, bits = [nets.get(key)], width
        if any(p is None for p in parts):
            result["no_complete_name"] += 1
        elif any(len(p["bits"]) != bits for p in parts):
            result["changed_width"] += 1
        elif any(source not in p["attributes"].get("src", "").split("|") for p in parts):
            result["no_exact_span"] += 1
        elif any(not isinstance(bit, int) for p in parts for bit in p["bits"]):
            result["contains_literal"] += 1
        else:
            result["exact"] += 1
    require(result.total() == len(entries), "signals left unclassified")
    return dict(result)


def inspect(root, design):
    boot = design == "boot"
    netmap = load(root / ("v/netmap.json" if boot else "netmap.json"))
    top = netmap["top"]
    require(top == ("Board" if boot else TOPS[design]), "mismatched design")
    counts = {}
    for fmt in FORMATS:
        name = INPUTS[fmt][0] if boot else "design." + fmt
        counts[fmt] = {}
        for stage in ("generic", "mapped", "routed"):
            folder = root / fmt
            routing = stage == "routed"
            if routing and fmt == "gates":
                require(not (folder / "routed.json").exists(), "revisit capacity")
                continue
            if routing and not boot and fmt == REFERENCE[design]:
                folder = root.parent / "reference" / design
                if design == "dual":
                    folder = folder / "seed41"
            # verified_ram mapped the byte-identical ram.sv, not the generic build's design.sv.
            filename = "ram.sv" if (design, fmt) == ("masked", "sv") and stage != "generic" else name
            entries = list(signals(netmap, fmt, filename))
            require(len({k for k, _, _ in entries}) == len(entries), "ambiguous flattened name")
            module = load(folder / (stage + ".json"))["modules"]["top" if routing else top]
            counts[fmt][stage] = trace(module, entries, routing)
            require(counts[fmt][stage].get("exact"), "no corroborated signals")
    return dict(instances=len(netmap["paths"]), signals=len(entries), formats=counts)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--hx", type=Path, required=True)
    cli.add_argument("--boot", type=Path, required=True)
    args = cli.parse_args()
    memory = load(args.hx / "results.json")
    system = load(args.boot / "results.json")
    require(memory["compiler"] == system["compiler"]["sha256"], "mixed Xumi binaries")
    data = {name: inspect(args.hx / name, name) for name in TOPS}
    data["boot"] = inspect(args.boot, "boot")
    print(json.dumps(data, indent=2, sort_keys=True))
