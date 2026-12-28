"""Check the physical interface, both clocks, storage, mapping and all four replays."""
from collections import Counter
import json

from . import FORMATS, SOURCES, compare_pins, digest, require
from ..reference import INPUTS, OUTPUTS

FILES = {"v": "dut.v", "sv": "dut.sv", "rtlil": "word.il", "gates": "gates.il"}


def part(text, spot):
    return text.splitlines()[spot["line"]-1].encode()[spot["column"]-1:spot["end_column"]-1].decode()


def audit_map(audit):
    work = audit.work
    data = audit.xdl("netmap", "--emit", "netmap")
    (work/"map.json").write_text(data)
    doc = json.loads(data)
    sources = {p: digest(work/p) for p in SOURCES}
    require(doc["sources"] == sources and doc["top"] == "Capture", "stale input identities")
    defs = doc["definitions"]
    top = defs["Capture"]
    require(set(defs) == {"Capture", "Stamp", "Ledger"}
            and all(v["source"] == k+".xdl" for k, v in defs.items()), "wrong modules")
    instances = {k: v["definition"] for k, v in top["instances"].items()}
    require(sorted(instances.values()) == ["Ledger", "Stamp"]
            and len(doc["paths"]) == 3, "unexpected child instances")
    domains = {info["clock"]: domain for domain, info in top["domains"].items()}
    require(set(domains) == {"sample_clk", "log_clk"} and len(top["domains"]) == 2, "expected two clocks")
    for name, edge in (("sample_clk", "rising"), ("log_clk", "falling")):
        row = top["domains"][domains[name]]
        require(row["edge"] == edge and row["reset"] == dict(signal="rst_n", mode="async_sync",
                active_high=False, release_stages=2, priority="before_update"), f"wrong {name} controls")
    mem, = top["memories"].values()
    require((mem["width"], mem["depth"], mem["domain"], mem["read"]["latency"])
            == (13, 4, domains["sample_clk"], 0) and mem["write"]["async_assertion"] ==
            dict(signal="rst_n", active_high=False), "expected one 13x4 FIFO")
    ports = {name: s for name, s in top["signals"].items() if s["role"] in ("input", "output")}
    require(ports.keys() == (INPUTS | OUTPUTS).keys(), "wrong external interface")
    outputs = {}
    verify = ["--verify-map", "map.json"]
    for fmt in FORMATS:
        text = audit.xdl(fmt, "--emit", fmt)
        path = work/FILES[fmt]
        path.write_text(text)
        require(doc["outputs"][fmt]["sha256"] == digest(path), f"different {fmt}")
        outputs[fmt] = text
        verify.extend(["--verify-"+fmt, path.name])
    checked = json.loads(audit.xdl("verify", *verify))
    require(checked == dict(ok=True, top="Capture", verified=["map", *sorted(FORMATS)]), "verify-map")
    src = (work/SOURCES[0]).read_text()
    for signal, width in (INPUTS | OUTPUTS).items():
        info = ports[signal]
        role = "input" if signal in INPUTS else "output"
        domain = None
        if signal not in ("sample_clk", "log_clk", "rst_n"):
            domain = domains["sample_clk" if signal in ("offer", "amplitude", "space", "next_id") else "log_clk"]
        require((info["msb"], info["lsb"], info["role"], info["domain"]) == (width-1, 0, role, domain)
                and part(src, info["source"]) == signal, signal)
        for fmt in ("v", "sv"):
            require(part(outputs[fmt], info[fmt]) == info[fmt]["name"], f"{fmt} {signal} range")
    for alias, inst in top["instances"].items():
        child = defs[inst["definition"]]
        domain, = child["domains"].values()
        clock = "sample_clk" if inst["definition"] == "Stamp" else "log_clk"
        require(inst["pins"][domain["clock"]]["references"] == [clock]
                and inst["pins"]["rst_n"]["references"] == ["rst_n"]
                and domain["edge"] == top["domains"][domains[clock]]["edge"],
                f"{alias} clock binding")
        for pin, info in inst["pins"].items():
            for fmt in ("v", "sv"):
                require(part(outputs[fmt], info[fmt]) == info[fmt]["name"], f"{fmt} {alias}.{pin}")
    # A stale emitted file must fail verification even with the right map.
    (work/"dut.v").write_text(outputs["v"]+"\n")
    require(not audit.xdl("stale", *verify, error="E_STALE_RTL"), "stale output accepted")
    (work/"dut.v").write_text(outputs["v"])
    require(json.loads(audit.xdl("map-recovered", *verify)) == checked, "repair changed map")
    return dict(sources=sources, netmap=digest(work/"map.json"), outputs=doc["outputs"], instances=instances,
                domains=domains, ports=len(ports), pins=sum(len(v["pins"]) for v in top["instances"].values()))


def replay(audit, mode, label, filename, expected, fault=None):
    dialect = "-g2012" if filename.endswith(".sv") else "-g2005"
    audit.call(label+"-build", "iverilog", dialect, "-s", "tb", "-o", label+".sim", filename, "tb.v")
    text = audit.call(label+"-run", "vvp", label+".sim")
    (audit.work/(label+".actual")).write_text(text)
    mismatch = compare_pins(expected, text)
    require(mismatch == fault, f"{label} unexpected first difference {mismatch}, wanted {fault}")
    if not fault:
        require(text == (audit.work/(mode+".txt")).read_text(), f"{label} differs from sealed trace")
    return mismatch


def hardware(audit, mode, fmt, expected):
    direct = fmt in ("rtlil", "gates")
    raw = fmt+"-raw.v" if direct else FILES[fmt]
    mapped = fmt+"-mapped.v"
    load = (f"read_rtlil {FILES[fmt]}" if direct else
            f"read_verilog {'-sv' if fmt == 'sv' else ''} {FILES[fmt]}; proc")
    inspect = "" if direct else "opt_clean; memory_collect; "
    convert = f"write_verilog -noattr {raw}; " if direct else ""
    script = (f"{load}; hierarchy -check -top Capture; design -save original; "
              f"{inspect}check -assert; write_json {fmt}-raw.json; {convert}"
              "design -load original; synth -top Capture -flatten -noabc; check -assert; "
              f"scc -expect 0; select -assert-none t:$mem*; write_json {fmt}-mapped.json; "
              f"write_verilog -noattr {mapped}")
    audit.call(fmt+"-synth", "yosys", "-q", "-p", script)
    for kind, file in (("raw", raw), ("mapped", mapped)):
        replay(audit, mode, fmt+"-"+kind, file, expected)
    original = json.loads((audit.work/f"{fmt}-raw.json").read_bytes())["modules"]
    require(set(original) == {"Capture", "Stamp", "Ledger"}, "missing hardware module")
    top = original["Capture"]
    memories = [v for v in top["cells"].values() if v["type"] == "$mem_v2"]
    if fmt == "gates":
        storage = [v for v in top["cells"].values() if v["type"] == "$_DFFE_PP_"]
        require(len(storage) == 52 and not memories and all(v["connections"]["C"] ==
                top["ports"]["sample_clk"]["bits"] for v in storage), "wrong gate-level storage")
    else:
        mem, = memories
        values = tuple(int(mem["parameters"][k], 2) for k in ("SIZE", "WIDTH", "WR_PORTS", "RD_PORTS",
                                                            "WR_CLK_ENABLE", "WR_CLK_POLARITY", "RD_CLK_ENABLE"))
        require(values == (4, 13, 1, 1, 1, 1, 0) and mem["parameters"]["INIT"] == 52*"x"
                and mem["connections"]["WR_CLK"] == top["ports"]["sample_clk"]["bits"], "wrong RAM")
    unit = json.loads((audit.work/f"{fmt}-mapped.json").read_bytes())["modules"]["Capture"]
    tally, clocks = Counter(), Counter()
    clock = {unit["ports"][name]["bits"][0]: name for name in ("sample_clk", "log_clk")}
    for cell in unit["cells"].values():
        kind = cell["type"]
        if kind != "$scopeinfo":
            tally[kind] += 1
        if "DFF" in kind:
            pin, = cell["connections"]["C"]
            polarity = "P" if clock[pin] == "sample_clk" else "N"
            require(kind.split("_")[2].startswith(polarity), f"wrong polarity {pin}: {kind}")
            clocks[clock[pin]] += 1
    require(set(clocks) == {"sample_clk", "log_clk"}, "lost a clock")
    return dict(cells=sum(tally.values()), types=dict(tally), registers=dict(clocks),
                raw=digest(audit.work/raw), mapped=digest(audit.work/mapped), events=len(expected))
