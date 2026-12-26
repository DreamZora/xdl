"""Observe three Yosys passes on the default TraceTop fixture, before flattening.

Bit numbers are local to one module in one snapshot. Follow named pins and
their actual drivers between snapshots, never equal integers across files.
"""
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..syntax.verify_rtl import run, write_dut, yosys_read

LANE = "TraceLane$STEP$1"
SITES = {"left": "a", "right": "b"}


def _require(condition, reason):
    if not condition:
        raise ValueError(f"untracked: {reason}")


def _snapshots(rtl, target):
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        write_dut(work, rtl, target)
        run(work, "yosys", "-q", "-p",
            f"{yosys_read(target)}; hierarchy -check -top TraceTop; "
            "proc -noopt; check -assert; write_json before.json; "
            "opt_merge; check -assert; write_json merged.json; "
            "opt_clean -purge; check -assert; write_json cleaned.json")
        return [json.loads((work / f"{s}.json").read_text())["modules"]
                for s in ("before", "merged", "cleaned")]


def _check_sites(top, calls):
    seen = set()
    for site, out in SITES.items():
        cell = top["cells"][site]
        _require(cell["type"] == calls[site]["definition"] == LANE, site)
        ports = dict(clk="clk", rst="rst", data=f"data_{out}", value=out, twin=f"copy_{out}")
        for pin, port in ports.items():
            bits = top["ports"][port]["bits"]
            _require(cell["connections"][pin] == bits, f"TraceTop.{site}.{pin} -> {port}")
            if pin not in ("clk", "rst"):
                _require(len(bits) == len(set(bits)) == 8 and seen.isdisjoint(bits)
                         and all(type(b) is int for b in bits), f"aliased TraceTop.{site}.{pin}")
                seen.update(bits)


def _driver(lane, net, kind, pin="Y"):
    bits = lane["netnames"][net]["bits"]
    drivers = [name for name, cell in lane["cells"].items()
               if cell["type"] == kind and cell["connections"][pin] == bits]
    _require(len(drivers) == 1 and len(bits) == len(set(bits)) == 8
             and all(type(b) is int for b in bits), f"{LANE}.{net} {kind} driver")
    cell = lane["cells"][drivers[0]]
    if kind in ("$add", "$xor"):
        _require(cell["connections"]["A"] == lane["netnames"]["count"]["bits"]
                 and cell["connections"]["B"] == lane["ports"]["data"]["bits"],
                 f"{LANE}.{net} operands")
    return drivers[0]


def _sum_drivers(lane, aliases):
    result = []
    for name, port in (("add_a", "value"), ("add_b", "twin")):
        key = name if aliases else port
        _require(lane["netnames"][key]["bits"] == lane["ports"][port]["bits"],
                 f"{LANE}.{name} -> {port}")
        result.append(_driver(lane, key, "$add"))
    return result


def _deleted(before, merged, cleaned):
    # Require the same XOR up to cleanup, no consumers of any bit of its
    # result, then exactly that cell removed. Losing a wire name is insufficient.
    dead = _driver(merged, "unused", "$xor")
    _require(_driver(before, "unused", "$xor") == dead, "unused before opt_merge")
    unused = set(merged["netnames"]["unused"]["bits"])
    for cell in merged["cells"].values():
        for pin, bits in cell["connections"].items():
            if cell["port_directions"][pin] == "input":
                _require(unused.isdisjoint(bits), f"unused drives {cell['type']}.{pin}")
    for port in merged["ports"].values():
        _require(unused.isdisjoint(port["bits"]), "unused reaches interface")
    _require(set(cleaned["cells"]) == set(merged["cells"]) - {dead}
             and not any(c["type"] == "$xor" for c in cleaned["cells"].values())
             and "unused" not in cleaned["netnames"], "opt_clean deletion")
    return dead


def _observe(snapshots, target, mapping):
    _require(len(snapshots) == 3, "incomplete Yosys snapshots")
    definitions = mapping["definitions"]
    definition = definitions[LANE]

    def origin(name):
        signal = definition["signals"][name]
        role = "reg" if name == "count" else "let"
        _require((signal["role"], signal["msb"], signal["lsb"], signal[target]["name"])
                 == (role, 7, 0, name), f"{LANE}.{name} origin")
        return dict(name=name, file=definition["source"], source=signal["source"],
                    rtl=signal[target], msb=7, lsb=0)

    for modules in snapshots:
        _check_sites(modules["TraceTop"], definitions["TraceTop"]["instances"])
    before, merged, cleaned = (modules[LANE] for modules in snapshots)
    dff = _driver(cleaned, "count", "$dff", "Q")
    for lane in (before, merged):
        _require(_driver(lane, "count", "$dff", "Q") == dff, "count storage")
    old = _sum_drivers(before, True)
    new = _sum_drivers(merged, True)
    final = _sum_drivers(cleaned, False)
    _require(len(set(old)) == 2 and new[0] == new[1] and new == final
             and new[0] in old and (set(old) & set(merged["cells"])) == {new[0]},
             "missing 2:1 opt_merge reduction")
    dead = _deleted(before, merged, cleaned)
    instances = [f"TraceTop.{site}" for site in SITES]
    # Keep local bit vectors LSB first. The top-level output nets at each
    # instance remain distinct even when two leaf drivers have been merged.
    witnesses = {}
    for stage, lane in zip(("before", "merged", "cleaned"), (before, merged, cleaned)):
        names = ["count", "data", "value", "twin"]
        if stage != "cleaned":
            names += ["add_a", "add_b", "unused"]
        witnesses[stage] = {name: lane["netnames"][name]["bits"] for name in names}
    sites = {site: snapshots[-1]["TraceTop"]["cells"][site]["connections"] for site in SITES}
    return dict(definition=LANE, instances=instances, leaf_bits=witnesses, final_site_bits=sites,
                copied=dict(origin=origin("count"), reason="two hierarchical instances",
                            destinations=[dict(instance=i, cell=dff, pin="Q") for i in instances]),
                merged=dict(origins=[origin("add_a"), origin("add_b")], reason="opt_merge",
                            before=old, cell=new[0], pin="Y", ports=["value", "twin"]),
                deleted=dict(origin=origin("unused"), reason="opt_clean -purge, no loads",
                             before=dead, destinations=[]),
                untracked=[])


def inspect(rtl: str, target: str, mapping: dict) -> dict:
    """Require complete evidence for the four selected sources in both instances."""
    digest = hashlib.sha256(rtl.encode()).hexdigest()
    try:
        _require(target in ("sv", "v") and mapping["outputs"][target]["sha256"] == digest,
                 f"unexpected {target} artifact")
        report = _observe(_snapshots(rtl, target), target, mapping)
    except (KeyError, TypeError) as exc:
        raise ValueError(f"untracked: missing TraceTop evidence {exc}") from exc
    return dict(target=target, sha256=digest, **report)
