"""Cross-check the same physical pins on both RTL dialects and both IL outputs."""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from hashlib import sha256
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from ...stage7a.runner import check_hierarchy, check_ports, invoke, success
from ...stage7d.measure import digest, version
from ...stage8a.system_netlist import RTL, TARGETS
from ...stage8b.hardware.audit import mapped
from ...syntax.verify_rtl import run, yosys_read
from .pins import INPUTS, OUTPUTS, TOP, inspect, testbench

CLOCKS = {"sys": "sys_clk", "serial": "io_clk"}
FILES = dict(sv="input.sv", v="input.v", rtlil="word.il", gates="bit.il")


def tools(compiler):
    return dict(xumi=version(compiler, "--version"), compiler_sha256=digest(compiler),
                yosys=version("yosys", "-V"), iverilog=version("iverilog", "-V"), vvp=version("vvp", "-V"))


def project(work, compiler):
    from ..generate import materialize

    command = [compiler, *materialize(work, mode="handoff", div=25, debug=False)]
    success(invoke(work, command, "--emit", "netmap", "-o", "map.json", timeout=120))
    mapping = json.loads((work/"map.json").read_bytes())
    sources = {p.name: digest(p) for p in work.glob("*.xdl")}
    images = {p.name: digest(p) for p in work.glob("*.hex")}
    if mapping["top"] != TOP or mapping["sources"] != sources or len(images) != 2:
        raise ValueError("missing or different top, sources or images")
    graph = {name: {k: child["definition"] for k, child in unit["instances"].items()}
             for name, unit in mapping["definitions"].items()}
    if (graph[TOP].get("machine") != "DmaSoc" or graph["DmaSoc"].get("cache") != "WordCache"
            or "transmitter" not in graph[TOP]):
        raise ValueError("expected the complete cached SoC and transmitter")
    domains = mapping["definitions"][TOP]["domains"]
    for name, clock in CLOCKS.items():
        info = domains[name]
        reset = dict(signal="rst_n", mode="async_sync", release_stages=2, active_high=False,
                     priority="before_update")
        if (info["clock"], info["edge"], info["reset"]) != (clock, "rising", reset):
            raise ValueError(f"unexpected top clock or reset {name}")
    verify = ["--verify-map", "map.json"]
    exports = {}
    for target, file in FILES.items():
        start = perf_counter_ns()
        success(invoke(work, command, "--emit", target, "-o", file, timeout=120))
        elapsed = perf_counter_ns()-start
        expected = mapping["outputs"][target]["sha256"]
        if digest(work/file) != expected:
            raise ValueError(f"{target}: changed artifact")
        exports[target] = dict(sha256=expected, bytes=(work/file).stat().st_size, export_ns=elapsed)
        verify.extend(["--verify-"+target, file])
    check = json.loads(success(invoke(work, command, *verify, timeout=120)))
    if check != dict(ok=True, top=TOP, verified=["map", *sorted(TARGETS)]):
        raise ValueError(f"unexpected verification result: {check}")
    return dict(sources=sources, images=images, netmap=digest(work/"map.json"),
                instances=len(mapping["paths"])-1, graph=graph, exports=exports)


def count(design):
    if set(design) != {TOP}:
        raise ValueError("expected a single flattened top")
    top = design[TOP]
    check_ports(top, INPUTS, OUTPUTS)
    cells = {k: v for k, v in top["cells"].items() if v["type"] != "$scopeinfo"}
    counts = mapped(dict(cells=cells))
    clocks = {top["ports"][pin]["bits"][0]: pin for pin in CLOCKS.values()}
    by_clock = Counter()
    for cell in cells.values():
        if "DFF" in cell["type"]:
            clk, = cell["connections"]["C"]
            if clk not in clocks:
                raise ValueError("mapped register with unexpected clock source")
            by_clock[clocks[clk]] += 1
    if set(by_clock) != set(CLOCKS.values()) or sum(by_clock.values()) != counts["flops"]:
        raise ValueError("missing clock or unaccounted sequential state")
    return dict(**counts, clocks=dict(by_clock), combinational=counts["cells"]-counts["flops"])


def synthesize(folder, graph, target):
    work = folder / target
    work.mkdir()
    file = FILES[target]
    shutil.copyfile(folder/file, work/file)
    (work/"bench.v").write_text(testbench())
    direct = target not in RTL
    load = f"read_rtlil {file}" if direct else yosys_read(target, "input")
    raw = "write_verilog -noattr raw.v" if direct else "proc; memory_share; memory_collect"
    script = (f"{load}; hierarchy -check -top {TOP}; design -save init; {raw}; "
              "check -assert; write_json raw.json; design -load init; "
              f"synth -flatten -top {TOP} -noabc; check -assert; scc -expect 0; "
              "select -assert-none t:$mem*; write_json cells.json; write_verilog -noattr mapped.v")
    start = perf_counter_ns()
    run(work, "/usr/bin/time", "-o", "rss", "-f", "%M", "yosys", "-q", "-p", script, timeout=300)
    elapsed = perf_counter_ns()-start
    original = json.loads((work/"raw.json").read_bytes())["modules"]
    check_hierarchy(original, graph, netlist=True)
    check_ports(original[TOP], INPUTS, OUTPUTS)
    for domain, clock in CLOCKS.items():
        top = original[TOP]
        release = top["netnames"][f"xumi${domain}$release"]["bits"]
        reset = top["netnames"][f"xumi${domain}$reset"]["bits"]
        if (len(set(release)) != 2 or release[1:] != reset
                or any(type(bit) is not int for bit in release)):
            raise ValueError(f"{clock}: wrong reset release chain")
    stats = count(json.loads((work/"cells.json").read_bytes())["modules"])
    print(target, stats["clocks"], "flops", flush=True)
    return dict(**stats, yosys_ns=elapsed, yosys_peak_kib=int((work/"rss").read_text()))


def play(folder, target, phase):
    work = folder / target
    file = ("mapped.v" if phase == "mapped" else FILES[target] if target in RTL else "raw.v")
    language = "-g2012" if file.endswith(".sv") else "-g2001"
    start = perf_counter_ns()
    run(work, "iverilog", language, "-tnull", file, timeout=300)
    run(work, "iverilog", language, "-s", "tb", "-o", phase, file, "bench.v", timeout=300)
    compiled = perf_counter_ns()
    trace = run(work, "vvp", phase, timeout=900)
    observed = inspect(trace)
    cost = dict(compile_ns=compiled-start, simulation_check_ns=perf_counter_ns()-compiled)
    print(target, phase, observed["bytes_hex"], observed["done"], flush=True)
    return trace, observed, cost


def agree(reference, result, label):
    if reference != result:
        for i, pair in enumerate(zip(reference.splitlines(), result.splitlines())):
            if pair[0] != pair[1]:
                pin = next(k for k, a, b in zip(OUTPUTS, *pair) if a != b)
                raise ValueError(f"{label} event {i} {pin}: expected {pair[0]}, got {pair[1]}")
        raise ValueError(f"{label}: incomplete trace")


def verify(compiler, jobs):
    identities = tools(compiler)
    with TemporaryDirectory(prefix="r8-hardware-") as tmp, ThreadPoolExecutor(max_workers=jobs) as pool:
        folder = Path(tmp)
        info = project(folder, compiler)
        builds = {pool.submit(synthesize, folder, info["graph"], t): t for t in TARGETS}
        replays, records = {}, {}
        for future in as_completed(builds):
            t = builds[future]
            records[t] = future.result()
            for phase in ("raw", "mapped"):
                replays[t, phase] = pool.submit(play, folder, t, phase)
        reference = None
        for key in TARGETS:
            for phase in ("raw", "mapped"):
                trace, observed, cost = replays[key, phase].result()
                if reference is None:
                    reference = trace
                agree(reference, trace, f"{key} {phase}")
                records[key][phase] = dict(**cost, sha256=observed["trace_sha256"])
    if tools(compiler) != identities:
        raise ValueError("compiler or tool changed during run")
    return dict(tools=identities, project=info, targets=records, observed=observed,
                bench_sha256=sha256(testbench().encode()).hexdigest())
