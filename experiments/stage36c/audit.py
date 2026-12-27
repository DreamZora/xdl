"""Trace the actual memory boundary before and after the coarse mapping passes."""

from collections import Counter
import json

from . import require


def inspect(path):
    module = json.loads(path.read_bytes())["modules"]["Ram"]
    cells = list(module["cells"].values())
    memories = [c for c in cells if c["type"] == "$mem_v2"]
    if not memories:
        require(sum(c["type"] == "$_DFFE_PP_" for c in cells) == 4096, "missing array FFs")
        return dict(array_ff=4096)
    mem, = memories
    p, pins = mem["parameters"], mem["connections"]
    init = "".join(f"{(0x9E37*i+0x5A91)%65536:016b}" for i in reversed(range(256)))
    require(int(p["SIZE"], 2) == 256 and int(p["WIDTH"], 2) == 16 and int(p["RD_PORTS"], 2) == 1
            and p["RD_COLLISION_X_MASK"] == "0"*int(p["WR_PORTS"], 2)
            and p["INIT"] == init, "memory shape, collision or image changed")
    read = pins["RD_DATA"]
    consumers = []
    for c in cells:
        for pin, bits in c["connections"].items():
            if c["port_directions"][pin] == "input" and set(read).intersection(bits):
                require(bits == read, "unexpected partial read dependency")
                consumers.append(c["type"]+"."+pin)
    sync = bool(int(p["RD_CLK_ENABLE"], 2))
    require(sync == (read == module["ports"]["q"]["bits"]), "unexpected read FF")
    if sync:
        require(pins["RD_CLK"] == module["ports"]["clk"]["bits"] and p["RD_CLK_POLARITY"] == "1"
                and pins["RD_SRST"] == module["ports"]["rst"]["bits"]
                and p["RD_SRST_VALUE"] == "0"*16, "read controls")
    return dict(read_clocked=sync, transparent=int(p["RD_TRANSPARENCY_MASK"], 2),
                write_ports=int(p["WR_PORTS"], 2), fanout=sorted(consumers))


def check(work, mode, writes, fmt, log):
    early, coarse = (inspect(work/(phase+".json")) for phase in ("early", "coarse"))
    mapped = json.loads((work/"mapped.json").read_bytes())["modules"]["Ram"]["cells"]
    cells = Counter(c["type"] for c in mapped.values())
    require(set(cells) <= {"SB_RAM40_4K", "SB_DFFE", "SB_DFFESR", "SB_DFF", "SB_DFFSR", "SB_LUT4"},
            f"unexpected model set {cells}")
    ff = sum(n for name, n in cells.items() if name.startswith("SB_DFF"))
    uses_block = mode == "old" or (writes == "whole" and fmt in ("sv", "v"))
    evidence = [s.strip() for s in log.splitlines()
                if s.startswith(("Checking read port", "    Write port 0:", "mapping memory Ram.",
                                 "Mapping memory ", "  created 256 $dff"))]
    if fmt == "gates":
        require(early == coarse == {"array_ff": 4096} and not evidence, "unexpected gate memory")
        uses_block = False
    else:
        require(not early["read_clocked"] and coarse["write_ports"] == 1, "unexpected grouping")
        require(coarse["read_clocked"] == uses_block and
                coarse["transparent"] == int(uses_block and mode == "new"), "wrong read mode")
        if uses_block:
            require(len(early["fanout"]) == 1 and not coarse["fanout"] and
                    "merging output FF to cell." in log and "mapping memory Ram.cells via $__ICE40_RAM4K_" in log,
                    "missing merge")
        else:
            require(early["fanout"] == coarse["fanout"] == ["$and.A", "$mux.A"]
                    and "no output FF found." in log and "no address FF found." in log
                    and "created 256 $dff cells and 0 static cells of width 16." in log,
                    "expected two consumers and FF mapping")
    require(cells["SB_RAM40_4K"] == int(uses_block) and (ff < 256 if uses_block else ff == 4112),
            "unexpected resource shape")
    return dict(early=early, coarse=coarse, evidence=evidence, cells=dict(cells), flops=ff)
