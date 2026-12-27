"""Follow the actual q->delayed wiring and sum the HX1K SDF arcs, in ps."""
from collections import defaultdict
import json
import re

from .shared import require


def block_modes(work, cells):
    """Correlate active RAM sites, modes and specified bits with decoded INITs."""
    decoded = (work/"raw.v").read_text()
    sites = re.split(r"^// RAM TILE (\d+) (\d+)\n", decoded, flags=re.M)[1:]
    tiles = {f"X{x}/Y{y}/ram": body for x,y,body in zip(*[iter(sites)]*3, strict=True)}
    result = {}
    for cell in cells.values():
        if cell["type"] != "ICESTORM_RAM":
            continue
        site = cell["attributes"]["NEXTPNR_BEL"]
        body = tiles.pop(site)
        p = cell["parameters"]
        read, write = int(p["READ_MODE"], 2), int(p["WRITE_MODE"], 2)
        require(f".READ_MODE({read})" in body and f".WRITE_MODE({write})" in body
                and ".RCLK(pin_21)" in body and ".WCLK(pin_21)" in body, "mode or clock mismatch")
        fields = re.findall(r"\.(INIT_[0-9A-F])\(256'h([0-9a-f]{64})\)", body)
        require(len(fields) == len(dict(fields)) == 16, "missing decoded init")
        count = 0
        for key, value in fields:
            before, after = p[key], f"{int(value,16):0256b}"
            require(all(x == "x" or x == y for x,y in zip(before,after,strict=True)), "changed init")
            count += 256 - before.count("x")
        result[site] = dict(read=read, write=write, specified=count)
    logical_bits = 16 * len((work/"data.hex").read_text().splitlines())
    require(not tiles and (not result or sum(v["specified"] for v in result.values()) == logical_bits),
            "RAM count or image coverage")
    return result


def parse(sdf):
    # Only the nextpnr HX single-corner SDF form is accepted. Both edges and
    # min/typ/max must agree on every arc we use.
    require("(TIMESCALE 1ps)" in sdf and "(DIVIDER /)" in sdf, "different SDF units")
    delay = r"\((\d+):\1:\1\) \(\1:\1:\1\)"
    nets, paths, setup = {}, {}, defaultdict(dict)
    for line in sdf.replace("\\", "").splitlines():
        row = line.strip()
        if row.startswith("(INSTANCE "):
            instance = row[10:-1]
        elif row.startswith("(INTERCONNECT "):
            _, src, dst, timing = row.split(maxsplit=3)
            match = re.fullmatch(delay+r"\)", timing)
            require(match and dst not in nets, f"different route arc {row}")
            nets[dst] = (src, int(match[1]))
        elif row.startswith("(IOPATH "):
            _, src, dst, timing = row.split(maxsplit=3)
            match = re.fullmatch(delay+r"\)", timing)
            require(match, f"different logic arc {row}")
            paths[instance, src, dst] = int(match[1])
        elif row.startswith("(SETUPHOLD "):
            match = re.fullmatch(r"\(SETUPHOLD \((pos|neg)edge (I[0-3])\) \(posedge CLK\) "
                                 r"\((\d+):\3:\3\) \(0:0:0\)\)", row)
            if match:
                setup[instance, match[2]][match[1]] = int(match[3])
    return nets, paths, setup


def report(work):
    cells = json.loads((work/"routed.json").read_bytes())["modules"]["top"]["cells"]
    timing = json.loads((work/"timing.json").read_bytes())
    nets, arcs, setup = parse((work/"delay.sdf").read_text())
    clock = "clk$SB_IO_IN_$glb_clk"
    freq = timing["fmax"]
    require(list(freq) == [clock] and freq[clock]["achieved"] >= freq[clock]["constraint"] == 25,
            "different clock or unmet target")
    event = "posedge "+clock
    critical, = [v["path"] for v in timing["critical_paths"] if v["from"] == v["to"] == event]
    period = sum(round(1000*edge["delay"]) for edge in critical)
    require(period == round(1e6/freq[clock]["achieved"]), "inconsistent clock report")

    def follow(dst, chain):
        src, wire = nets[dst]
        cell, port = src.rsplit("/", 1)
        obj = cells[cell]
        dest, pin = dst.rsplit("/", 1)
        require(obj["connections"][port] == cells[dest]["connections"][pin],
                "different routed connection")
        ram = obj["type"] == "ICESTORM_RAM"
        require((ram and port.startswith("RDATA_")) or (obj["type"] == "ICESTORM_LC" and port == "O"),
                f"unsupported read-path primitive {src}")
        if ram or obj["parameters"]["DFF_ENABLE"] == "1":
            launch = "RCLK" if ram else "CLK"
            require(obj["connections"][launch] == clk, "different launch clock")
            tco = arcs[cell, launch, port]
            yield (tco+wire, ram, src, ((dst, wire),), tco)
            return
        require(cell not in chain, "combinational cycle")
        for ip, bits in obj["connections"].items():
            if bits and re.fullmatch("I[0-3]", ip):
                for ps, block, start, path, tco in follow(cell+"/"+ip, chain | {cell}):
                    gate = arcs[cell, ip, port]
                    yield (ps+gate+wire, block, start, path+((src, gate), (dst, wire)), tco)

    lc = {c["connections"]["O"][0]: k for k,c in cells.items()
          if c["type"] == "ICESTORM_LC" and c["connections"]["O"]}
    blocks = {k for k,c in cells.items() if c["type"] == "ICESTORM_RAM"}
    q_delay, longest, from_ram, captures, feedback = [], [], [], [], []
    seen_blocks = set()
    for bit in range(16):
        def bus(name):
            return cells[f"{name}[{bit}]$sb_io"]["connections"]["D_OUT_0"]
        sink = lc[bus("delayed")[0]]
        captures.append(sink)
        ff = cells[sink]
        clk = ff["connections"]["CLK"]
        require(ff["parameters"]["DFF_ENABLE"] == "1" and ff["parameters"]["NEG_CLK"] == "0"
                and int(ff["parameters"]["LUT_INIT"], 2) == 2 and ff["connections"]["I0"] == bus("q")
                and all(not ff["connections"][p] for p in ("I1", "I2", "I3")), "not a direct capture")
        edges = setup[sink, "I0"]
        require(edges.keys() == {"pos", "neg"} and edges["pos"] == edges["neg"], "missing setup")
        dest = sink+"/I0"
        pad = edges["pos"]
        q_delay.append(nets[dest][1]+pad)
        paths = list(follow(dest, {sink}))
        require(paths, f"no launch on {dest}")
        launched = {s.rsplit("/", 1)[0] for _,ram,s,_,_ in paths if ram}
        require(launched <= blocks and bool(launched) == bool(blocks), "missing RAM data path")
        seen_blocks.update(launched)
        if any(s == sink+"/O" for _, _, s, _, _ in paths):
            feedback.append(bit)
        longest.append(max(paths)[0]+pad)
        if blocks:
            from_ram.append(max(row[0] for row in paths if row[1])+pad)
        if longest[-1] == max(longest):
            _, is_ram, start, steps, tco = max(paths)
            peak = dict(bit=bit, start=start, tco_ps=tco, setup_ps=pad, ram=is_ram, arcs=steps)
    require(seen_blocks == blocks and len(set(captures)) == 16 and max(longest) <= period,
            "sink coverage or period mismatch")
    critical_sink = critical[-1]["to"]["cell"]
    if critical_sink in captures:
        require(longest[captures.index(critical_sink)] == period, "critical path differs from SDF")
    return dict(blocks=block_modes(work, cells), period_ps=period,
                ends_at_sink=critical_sink in captures, q_wire_setup_ps=q_delay,
                launch_sink_ps=longest, ram_sink_ps=from_ram, peak=peak, feedback=feedback)
