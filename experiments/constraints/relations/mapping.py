"""Bind the reviewed CDC endpoints by connectivity on each actual mapped netlist."""
import json
import re
import shutil

from ...stage7a.runner import invoke, success
from ...stage7d.measure import digest
from ...sta_probe.ihp.check import CASES
from ...syntax.verify_rtl import run
from . import CHAINS, HERE, SCENARIOS, bind, require

DFF = "sg13g2_dfrbpq_1"
INV = "sg13g2_inv_1"
BUF = "sg13g2_buf_1"
LIBRARY, LIB_DIGEST, *_ = CASES[1]


def export(work, compiler, libs):
    lib = libs/f"sg13g2_stdcell_{LIBRARY}.lib"
    require(digest(lib) == LIB_DIGEST, "LIBERTY", LIBRARY)
    shutil.copyfile(lib, work/"map.lib")
    shutil.copyfile(HERE.parents[2]/"examples/storage/event.xum", work/"event.xum")
    reports = {}
    for label in ("inputs", "divided"):
        file = f"{label}.xumt"
        shutil.copyfile(HERE/file, work/file)
        shutil.copyfile(HERE/f"{label}.v", work/f"{label}.v")
        command = [compiler, "event.xum", "--timing", file]

        def call(*args):
            return success(invoke(work, command, *args))

        meta = json.loads(call("--emit", "netmap"))
        timing = json.loads(call("--emit", "timing"))
        require(meta["timing"] == timing and meta["top"] == "EventBridge", "SNAPSHOT", file)
        for fmt in ("v", "rtlil"):
            code = call("--emit", fmt)
            path = work/f"event.{fmt}"
            if path.exists():
                require(path.read_text() == code, "RTL", fmt)
            path.write_text(code)
        manifest = label+".netmap"
        (work/manifest).write_text(json.dumps(meta, sort_keys=True, indent=2)+"\n")
        verified = json.loads(call("--verify-map", manifest, "--verify-v", "event.v",
                                   "--verify-rtlil", "event.rtlil"))
        require(verified["ok"] and sorted(verified["verified"]) == ["map", "rtlil", "v"],
                "SNAPSHOT", manifest)
        run(work, "yosys", "-q", "-p", f"read_verilog {label}.v; write_json {label}.json")
        board = json.loads((work/f"{label}.json").read_bytes())["modules"]["ClockBoard"]
        verify_wrapper(board, label)
        reports[label] = timing
    for name, spec in SCENARIOS.items():
        bind(name, spec, reports[spec["board"]])
    run(work, "yosys", "-q", "-p", "read_liberty -ignore_miss_func map.lib; write_verilog -noattr cells.v")
    return reports, meta["definitions"]["EventBridge"]


def verify_wrapper(module, board):
    cells = module["cells"]
    ports = {key: item["bits"] for key, item in module["ports"].items()}
    require(cells["bridge"]["type"] == "EventBridge", "BOARD", board)
    pins = cells["bridge"]["connections"]
    required = {"clk_src", "rst_n", "valid_in", "ready_in", "ready_out", "valid_out"}
    require(pins.keys() == required | {"clk_dst"} and ports.keys() ==
            (required if board == "divided" else pins.keys()) and
            all(pins[k] == value for k, value in ports.items()), "PORTS", board)
    if board == "inputs":
        require(set(cells) == {"bridge"} and "clk_dst" in ports, "BOARD", board)
        return
    require(set(cells) == {"bridge", "divider", "feedback"} and "clk_dst" not in ports,
            "BOARD", board)
    divider, inverter = cells["divider"], cells["feedback"]
    d, f = divider["connections"], inverter["connections"]
    require(divider["type"] == DFF and inverter["type"] == INV
            and d["CLK"] == ports["clk_src"] and d["RESET_B"] == ports["rst_n"]
            and d["Q"] == f["A"] == pins["clk_dst"] and d["D"] == f["Y"]
            and len({d[k][0] for k in ("CLK", "D", "Q", "RESET_B")}) == 4, "DIVIDER", board)


def paths(top, metadata, fmt):
    q, gates = {}, {}
    for key, cell in top["cells"].items():
        pins = cell["connections"]
        if cell["type"] == DFF:
            bit, = pins["Q"]
            require(type(bit) is int and bit not in q and re.fullmatch("g[0-9]+", key), "FLOP", key)
            q[bit] = key
        elif cell["type"] in (INV, BUF):
            invert = cell["type"] == INV
            bit, = pins["Y" if invert else "X"]
            gates[bit] = pins["A"][0], invert
    require(len(q) == 14, "FLOP", "expected all 14 flops")

    def origin(bit):
        visited, negative = set(), False
        while bit in gates:
            require(bit not in visited, "CYCLE", bit)
            visited.add(bit)
            bit, inverted = gates[bit]
            negative ^= inverted
        return bit, negative

    signals = metadata["signals"] | metadata["generated"]
    pairs = {}
    for name, chain in CHAINS.items():
        launch = "src" if name in ("request", "writer_up") else "dst"
        capture = "dst" if launch == "src" else "src"
        cells = []
        for index, key in enumerate(chain):
            record = signals[key]
            net = top["netnames"][key]
            require(record["lsb"] == record["msb"] == 0 and record["source"]["line"] == 8,
                    "ORIGIN", key)
            domain = launch if index == 0 else capture
            if index == 1:
                # Generated meta stages have Verilog anchors and a named
                # single-bit net in both mappings. Require their CDC marker.
                require(record["role"] == "sync_meta" and record["v"]["name"] == key, "META", key)
            else:
                require(record["domain"] == domain and record[fmt]["name"] == key, "DOMAIN", key)
            if index:
                require(net["attributes"].get("ASYNC_REG") == "TRUE", "MARKER", key)
            bit, = net["bits"]
            out, inverted = origin(bit)
            require(out in q and not inverted, "ENDPOINT", key)
            cell = q[out]
            pins = top["cells"][cell]["connections"]
            clock = metadata["domains"][domain]
            expected = "rising" if domain == "src" else "falling"
            require(clock["edge"] == expected and clock["clock"] == "clk_"+domain
                    and origin(pins["CLK"][0]) == (top["ports"][clock["clock"]]["bits"][0],
                                                     expected == "falling"), "EDGE", key)
            if index:
                require(pins["D"] == top["netnames"][chain[index-1]]["bits"], "WIRING", key)
            cells.append(cell)
        pairs[name] = cells
    require(len({c for group in pairs.values() for c in group}) == 12, "ALIAS", fmt)
    return pairs


def synthesize(work, fmt, metadata):
    folder = work/fmt
    folder.mkdir()
    read = "read_verilog ../event.v" if fmt == "v" else "read_rtlil ../event.rtlil"
    script = (f"{read}; synth -top EventBridge -noabc; check -assert; scc -expect 0; "
              "dfflibmap -liberty ../map.lib; abc -exe yosys-abc -liberty ../map.lib; "
              "clean; rename -enumerate -pattern g%; write_json mapped.json; "
              "write_verilog -noattr -simple-lhs mapped.v")
    (folder/"map.ys").write_text(script+"\n")
    (folder/"yosys.log").write_text(run(folder, "yosys", "-s", "map.ys"))
    module = json.loads((folder/"mapped.json").read_bytes())["modules"]["EventBridge"]
    pins = paths(module, metadata, fmt)
    run(folder, "iverilog", "-g2012", "-s", "Edges", "-o", "sim", "../cells.v", "mapped.v",
        "../divided.v", str(HERE/"edges.v"))
    log = run(folder, "vvp", "sim")
    edges = {k: list(map(int, re.findall(rf"^{k} (\d+)$", log, re.M))) for k in ("SOURCE", "RISE", "FALL")}
    master = list(range(15000, 89000, 10000))
    require(edges == dict(SOURCE=master, RISE=master[::2], FALL=master[1::2]), "SIM", edges)
    return pins, edges
