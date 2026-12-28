"""Replay raw Verilog/SV, converted IL and separately synthesized versions."""
from collections import Counter
import json

from ...rtl_map.audit import audit, token
from ...stage7a.runner import check_hierarchy, check_ports
from ...stage8a.tracking import _contains, _locations
from ...syntax.verify_rtl import yosys_read
from ..oracle import ports
from . import FILES, TOP, FORMATS, bitstring, command, digest, observe, require, run


def rtl_bench(inputs, outputs):
    names = ", ".join(f".{p}({p})" for p in [*inputs, *outputs])
    lines = ["module bench;", "integer i;"]
    for direction, group in (("reg", inputs), ("wire", outputs)):
        lines += [f"{direction} [{w-1}:0] {key};" for key, w in group.items()]
    lines += [f"{TOP} dut({names});", f"reg [{sum(inputs.values())-1}:0] data[0:2102];",
              "initial begin", '  $readmemb("drive.txt", data);',
              "  for (i=0; i<2103; i=i+1) begin", "    {"+", ".join(inputs)+"} = data[i];",
              '    #1; $display("'+" ".join("%b" for _ in outputs)+'", '+", ".join(outputs)+");",
              "  end", "end", "endmodule"]
    return "\n".join(lines)+"\n"


def check_memory(work, record, name, obj, design, text):
    src = (work/design["source"]).read_bytes().splitlines()
    require(token(src, record["source"]).decode() == name, name)
    for direction, fields in (("read", ("address", "enable")),
                              ("write", ("address", "data", "enable", "mask"))):
        access = record[direction]
        require(access["source"] == obj[direction]["at"], direction)
        for key in fields:
            if obj[direction].get(key) is None:
                continue
            endpoint = access[key]
            require(endpoint["source"] == design["nodes"][obj[direction][key]]["at"], key)
            for fmt in ("v", "sv"):
                require(token(text[fmt].splitlines(), endpoint[fmt]).strip(), key)
    require(len(record["gates"]["words"]) == obj["depth"], "one wire per memory row")
    for word in record["gates"]["words"]:
        line = text["gates"].splitlines()[word["line"]-1]
        require("wire width 12" in line and line.endswith("\\"+word["name"]), line)


def mapping(work, exe, modified):
    outputs = {}
    verify = ["--verify-map", "netmap.out"]
    for kind in ("signature", "ir", "timing", "map", "netmap", *FORMATS):
        path = work/(kind+".out")
        run(work, "emit-"+kind, *command(exe), "--emit", kind, "-o", path.name)
        if kind in FORMATS:
            verify.extend(["--verify-"+kind, path.name])
            outputs[kind] = path.read_text()
        else:
            outputs[kind] = json.loads(path.read_bytes())
    verified, err = run(work, "verify", *command(exe), *verify)
    require(not err and json.loads(verified) == dict(ok=True, top=TOP, verified=["map", *sorted(FORMATS)]),
            "incomplete mapping verification")
    sig = outputs["signature"]
    for group, wanted in zip(("inputs", "outputs"), ports(modified), strict=True):
        require({pin: data["width"] for pin, data in sig[group].items()} == wanted, group)
        for pin, data in sig[group].items():
            ty = "clock" if pin == "clk" else "bit" if wanted[pin] == 1 else f"uint[{wanted[pin]}]"
            require(data["type"] == ty, (pin, data["type"]))
    netmap = outputs["netmap"]
    require(netmap["sources"] == {file: digest(work/file) for file in FILES}, "source identity")
    for key, value in outputs["map"].items():
        if key != "format":
            _contains(netmap[key], value, key)
    sizes = audit(work, outputs)
    for fmt in ("rtlil", "gates"):
        sizes[fmt] = _locations(work, netmap, outputs[fmt], fmt, False)
    units = outputs["ir"]["definitions"]
    graph = {mod: {name: inst["definition"] for name, inst in unit.get("instances", {}).items()}
             for mod, unit in units.items()}
    require(sorted(units[k]["module"] for k in graph[TOP].values()) == ["PatchBank", "PatchFlow"],
            "missing child")
    registers, banks = {}, []
    for mod, unit in units.items():
        registers[mod] = sum(sig["width"] for sig in unit["signals"].values() if sig["role"] == "register")
        for name, store in unit.get("memories", {}).items():
            require(unit["module"] == "PatchBank" and store["kind"] == "ram" and
                    (store["depth"], store["width"], store["address_width"]) == (6, 12, 3)
                    and store["image"] is None, store)
            pin = unit["domains"][store["domain"]]
            require(pin["edge"] == "rising", pin)
            record = netmap["definitions"][mod]["memories"][name]
            check_memory(work, record, name, store, unit, outputs)
            banks.append(dict(module=mod, name=name, mode=store["read"]["mode"],
                              latency=store["read"]["latency"], clock=pin["clock"]))
    bank, = banks
    hashes = {kind: digest(work/(kind+".out")) for kind in outputs}
    return dict(hashes=hashes, hierarchy=graph, registers=registers, bank=bank, locations=sizes)


def synth(work, fmt, mapping, modified):
    if fmt in ("sv", "v"):
        read = yosys_read(fmt) + "; proc"
        raw = "opt; memory_share; memory_collect; opt_clean; check -assert; write_json raw.json"
    else:
        read = "read_rtlil dut."+fmt
        raw = "write_json raw.json; write_verilog -noattr raw.v"
    start = f"{read}; hierarchy -check -top {TOP}; check -assert; "
    cmd = (start+"design -save clean; "+raw+"; design -load clean; "+
           f"synth -top {TOP} -flatten -noabc; check -assert; scc -expect 0; select -assert-none t:$mem*; "
           "write_json mapped.json; write_verilog -noattr mapped.v")
    run(work, "synthesis", "yosys", "-q", "-p", cmd)
    raw = json.loads((work/"raw.json").read_bytes())["modules"]
    mapped = json.loads((work/"mapped.json").read_bytes())["modules"]
    check_hierarchy(raw, mapping["hierarchy"], netlist=True)
    for mods in (raw, mapped):
        check_ports(mods[TOP], *ports(modified))
    require(set(mapped) == {TOP}, "unflattened hierarchy")
    bank = raw[mapping["bank"]["module"]]
    mem = [c for c in bank["cells"].values() if c["type"].startswith("$mem")]
    if fmt == "gates":
        require(not mem, "residual gate memory")
    else:
        cell, = mem
        params = cell["parameters"]
        fields = ("SIZE", "WIDTH", "RD_PORTS", "WR_PORTS", "WR_CLK_ENABLE", "WR_CLK_POLARITY")
        require(tuple(int(params[k], 2) for k in fields) == (6, 12, 1, 1, 1, 1), params)
        pins = cell["connections"]
        clk = mapping["bank"]["clock"]
        require(params["INIT"] == "x"*72 and pins["WR_CLK"] == bank["ports"][clk]["bits"]
                and len(pins["RD_DATA"]) == len(pins["WR_DATA"]) == len(pins["WR_EN"]) == 12,
                "1R1W memory connections")
    cells = mapped[TOP]["cells"].values()
    kinds = Counter(c["type"] for c in cells)
    require(not any("LATCH" in c for c in kinds), "unexpected latch")
    sequential = sum(len(c["connections"]["Q"]) for c in cells if "DFF" in c["type"])
    require(sequential >= 72, "missing mapped state")
    logic = len(cells) - sequential - kinds["$scopeinfo"]
    return dict(cells=dict(kinds), flops=sequential, combinational=logic,
                mapped=digest(work/"mapped.v"))


def replay(work, name, source, outputs, rows, changed):
    mode = "-g2012" if source.endswith(".sv") else "-g2005"
    run(work, "compile-"+name, "iverilog", mode, "-s", "bench", "-o", name+".vvp", source, "bench.v")
    text, err = run(work, "run-"+name, "vvp", name+".vvp")
    require(not err, err)
    trace = []
    for line in text.splitlines():
        row = dict(zip(outputs, line.split(), strict=True))
        require(all(len(row[k]) == w and set(row[k]) <= set("01xz") for k, w in outputs.items()), row)
        trace.append(row)
    if changed is not None:
        first = observe(trace, outputs, changed)
        require(first is None, (work, name, "mutated model", first))
    return observe(trace, outputs, rows)


def hardware(work, exe, modified, rows, fault=None, changed=None):
    data = mapping(work, exe, modified)
    inputs, outputs = ports(modified)
    require(len(rows) == 701, "truncated workload")
    patterns = "".join("".join(bitstring(pins[k], width) for k, width in inputs.items())+"\n"
                       for source, _, _ in rows for pins in (dict(source, clk=c) for c in (0, 1, 0)))
    data["results"] = {}
    for fmt in FORMATS:
        folder = work/fmt
        folder.mkdir()
        (folder/("dut."+fmt)).write_bytes((work/(fmt+".out")).read_bytes())
        (folder/"bench.v").write_text(rtl_bench(inputs, outputs))
        (folder/"drive.txt").write_text(patterns)
        cost = synth(folder, fmt, data, modified)
        source = "dut."+fmt if fmt in ("v", "sv") else "raw.v"
        raw = replay(folder, "raw", source, outputs, rows, changed)
        mapped = replay(folder, "mapped", "mapped.v", outputs, rows, changed)
        require(raw == mapped == fault, (fmt, raw, mapped, fault))
        require((folder/"run-raw.stdout").read_bytes() == (folder/"run-mapped.stdout").read_bytes(),
                f"{fmt}: synthesis changed the observed trace")
        data["results"][fmt] = dict(cost=cost, first=raw, trace=digest(folder/"run-raw.stdout"))
    require(len({row["trace"] for row in data["results"].values()}) == 1, "format disagreement")
    return data
