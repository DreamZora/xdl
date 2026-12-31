"""Four independent outputs, their source maps and their synthesized forms."""
import json

from ..stage7a.runner import check_hierarchy, invoke, success
from ..stage7d.measure import digest
from ..syntax.verify_rtl import check_language, run, yosys_read
from . import FORMATS, bench
from .structure import domains, inspect, require

FILES = dict(sv="dut.sv", v="dut.v", rtlil="word.il", gates="bit.il")


def sources(work, command, design):
    success(invoke(work, command, "--emit", "netmap", "-o", "map.json"))
    mapping = json.loads((work / "map.json").read_text())
    hashes = {p.name: digest(work / p.name) for p in design.sources}
    require(mapping["top"] == design.top and mapping["sources"] == hashes, "wrong project map")
    check_hierarchy(mapping["definitions"], design.graph)
    for module, unit in mapping["definitions"].items():
        clocks = unit["domains"]
        require(set(clocks) == set(domains(module)), f"{module}: missing or extra domain")
        for domain, (clock, rising, external) in domains(module).items():
            info = clocks[domain]
            reset = dict(active_high=False, mode="async_sync", priority="before_update",
                         release_stages=2, signal=external)
            if module != design.top:
                reset.update(active_high=True, mode="async", release_stages=0, signal=f"xumi${domain}$reset")
            require(info["clock"] == clock and info["edge"] == ("rising" if rising else "falling")
                    and info["reset"] == reset, f"{module}.{domain}: invalid map")
    verify = ["--verify-map", "map.json"]
    for target, file in FILES.items():
        success(invoke(work, command, "--emit", target, "-o", file))
        info = mapping["outputs"][target]
        require(info["sha256"] == digest(work / file), f"map hash mismatch for {target}")
        verify.extend([f"--verify-{target}", file])
    result = json.loads(success(invoke(work, command, *verify)))
    require(result == dict(ok=True, top=design.top, verified=["map", *sorted(FORMATS)]),
            f"failed map round trip: {result}")
    return dict(sources=hashes, netmap_sha256=digest(work / "map.json"), outputs=mapping["outputs"])


def replay(work, design, events, target, fault=None):
    direct = target in ("rtlil", "gates")
    if direct:
        load = f"read_rtlil {FILES[target]}"
        raw_file = "raw.v"
    else:
        check_language(work, target)
        load = f"{yosys_read(target)}; proc"
        raw_file = FILES[target]
    # Keep raw inspection independent from the fresh general synthesis path.
    raw = "" if direct else "opt_clean; memory_collect; "
    raw += "check -assert; write_json raw.json"
    if direct:
        raw += "; write_verilog -noattr raw.v"
    script = (f"{load}; hierarchy -check -top {design.top}; design -save original; {raw}; "
              f"design -load original; synth -top {design.top} -flatten -noabc; check -assert; "
              "scc -expect 0; select -assert-none t:$mem*; write_json mapped.json; "
              "write_verilog -noattr mapped.v")
    run(work, "yosys", "-q", "-p", script, timeout=90)
    if direct:
        check_language(work, "v", "raw")
    check_language(work, "v", "mapped")
    bench.replay(work, design, events, raw_file, fault)
    bench.replay(work, design, events, "mapped.v", fault)


def path(work, design, events, target, fault):
    replay(work, design, events, target, fault)
    if fault:
        return {"raw_first": fault, "mapped_first": fault}
    before = json.loads((work / "raw.json").read_text())["modules"]
    after = json.loads((work / "mapped.json").read_text())["modules"]
    return inspect(before, after, design, target)


def hardware(work, command, design, events, fault=None):
    report = sources(work, command, design)
    bench.prepare(work, design, events)
    report["checks"] = {fmt: path(work, design, events, fmt, fault) for fmt in FORMATS}
    return report
