"""Replace only the storage/handshake sites in existing R4a/R4b callers."""

from ..axi_lite import protocol
from ..axi_lite.replay import TOPS
from ..evidence import read_bytes
from ..interconnect import replay as fabric
from ..interconnect.traffic import suite
from ..stage5.runner import edit
from ..stage13.cases import Case
from ..stage22.project import definition
from ..stage46a.projects import IMPORT
from . import REVISION


def span(text, start, end, replacement=""):
    first = text.index("        "+start)
    last = text.index("        "+end, first+1)
    return text[:first] + replacement + text[last:]


def bridge(src, packed):
    # Compare carrying AW in the fork against reusing the existing shared
    # AR/AW address register (the bridge only permits one outstanding request).
    data = "cat(addr & 4294967292, cat(strb, req_data))" if packed else "cat(strb, req_data)"
    width = 68 if packed else 36
    address = "slice(tx.data_a, 67, 36)" if packed else "tx.valid_a ? address : 0"
    src = span(src, "reg send_aw:", "reg send_ar:")
    src = span(src, "reg payload:", "let lane")
    src = span(src, "next send_aw", "next send_ar")
    src = span(src, "next payload", "drive req_ready")
    src = edit(src, "let wait_b = busy", f"""inst tx = Q.XFork2[W = {width}](clk = clk, rst = rst,
            valid_in = launch & write_en, data_in = {data},
            ready_a = awready, ready_b = wready)
        let wait_b = busy""")
    src = edit(src, "!send_aw & !send_w", "!tx.valid_a & !tx.valid_b")
    src = span(src, "drive awvalid", "drive bready", f"""        drive awvalid = tx.valid_a
        drive awaddr = {address}
        drive awprot = 0
        drive wvalid = tx.valid_b
        drive wdata = slice(tx.data_b, 31, 0)
        drive wstrb = slice(tx.data_b, 35, 32)
""")
    return IMPORT + src, {"tx": definition("queues", "XFork2", W=width)}


def device(src, skid, delay):
    children = {}
    if skid:
        src = span(src, "reg have_aw:", "reg pending_b:")
        src = span(src, "next have_aw", "next pending_b")
        src = span(src, "let aw_open", "let mapped", """        // Pending responses close both input slots, including on the B edge.
        inst address = Q.XSkid[W = 32](clk = clk, rst = rst,
            valid_in = awvalid & !pending_b, data_in = awaddr, ready_out = payload.valid_out)
        inst payload = Q.XSkid[W = 36](clk = clk, rst = rst,
            valid_in = wvalid & !pending_b, data_in = cat(wstrb, wdata), ready_out = address.valid_out)
        let aw_open = address.ready_in & !pending_b
        let w_open = payload.ready_in & !pending_b
        let pair = address.valid_out & payload.valid_out
        let addr = address.data_out
        let word = slice(payload.data_out, 31, 0)
        let mask = slice(payload.data_out, 35, 32)
""")
        children.update(address=definition("queues", "XSkid", W=32),
                        payload=definition("queues", "XSkid", W=36))
    if delay:
        src = span(src, "reg pending_b:", "reg data:")
        src = edit(src, "// AW and W", """let pending_b = ack.valid_out
        let pending_r = result.valid_out
        // AW and W""")
        src = span(src, "next pending_b", "next data")
        src = edit(src, "// Read-clear precedes", """inst ack = Q.XDelay[W = 2, N = 1](clk = clk, rst = rst,
            advance = !pending_b | bready, valid_in = pair,
            data_in = mapped ? OKAY : refused ? SLVERR : DECERR)
        let code = cat(!readable, !readable & (araddr != FAULT))
        inst result = Q.XDelay[W = 34, N = 1](clk = clk, rst = rst,
            advance = !pending_r | rready, valid_in = take_ar,
            data_in = cat(code, readable ? data : 0))

        // Read-clear precedes""")
        src = edit(src, "pending_b ? write_code : 0", "ack.data_out")
        src = edit(src, "pending_r ? reply : 0", "slice(result.data_out, 31, 0)")
        src = edit(src, "pending_r ? read_code : 0", "slice(result.data_out, 33, 32)")
        children.update(ack=definition("queues", "XDelay", W=2, N=1),
                        result=definition("queues", "XDelay", W=34, N=1))
    return IMPORT + src, children


def inbox(src):
    # XJoin2 allows replacement; the AXI slots explicitly forbid it and may
    # not expose a combinational path from BREADY to AWREADY or WREADY.
    src = span(src, "reg write_addr", "reg read_addr")
    src = span(src, "next write_addr", "next read_addr")
    src = edit(src, "let pair = have_aw & have_w", """inst pair_slot = Q.XJoin2[A = 35, B = 36](clk = clk, rst = rst,
            valid_a = save_aw, data_a = cat(awprot, awaddr),
            valid_b = save_w, data_b = cat(wstrb, wdata), ready_out = finish_w)
        let pair = pair_slot.valid_out
        let write_addr = slice(pair_slot.data_out, 67, 36)
        let write_prot = slice(pair_slot.data_out, 70, 68)
        let write_data = slice(pair_slot.data_out, 31, 0)
        let write_mask = slice(pair_slot.data_out, 35, 32)""")
    return IMPORT + src, {"pair_slot": definition("queues", "XJoin2", A=35, B=36)}


VARIANTS = dict(AxiBridge=("base", "packed", "fork"),
                AxiDevice=("base", "skid", "delay", "both"),
                AxiLoop=("base", "combined"),
                Fabric=("base", "join"))


def project(work, top, variant):
    stats, links = {}, {}
    if top == "Fabric":
        args, _ = fabric.prepare(work, "dual")
        interface, graph, links = fabric.design("dual")
        rows, counts = suite("dual")
        stats = {k: v for k, v in counts["ports"].items() if k.startswith("m")}
        case = Case(top, {}, interface.inputs, interface.outputs, rows)
    else:
        oracle, graph = TOPS[top]
        graph = {k: dict(children) for k, children in graph.items()}
        args = [top+".xdl"]
        for module in graph:
            path = module.split("$")[0] + ".xdl"
            (work / path).write_bytes(read_bytes(REVISION, f"examples/axi_lite/{path}"))
            if path != args[0]:
                args += ["--lib", path]
        rows = list(oracle.vectors())
        case = Case(top, {}, dict(clk=1, **oracle.INPUTS), oracle.OUTPUTS, rows)
        if top != "AxiLoop":
            links[""] = top == "AxiBridge"
            stats = protocol.check(rows, single=links[""])
        else:
            stats = dict(accepted=sum(x["req_valid"] & b["req_ready"] for x, _, b in rows),
                         delivered=sum(x["rsp_ready"] & b["rsp_valid"] & (1-x["rst"]) for x, _, b in rows),
                         effects=sum(a["effects"] - b["effects"] for x, a, b in rows if not x["rst"]))
    if variant != "base":
        for name in list(graph):
            module = name.split("$")[0]
            path = work / (module + ".xdl")
            if module == "AxiBridge":
                text, children = bridge(path.read_text(), variant == "packed")
            elif module == "AxiDevice":
                text, children = device(path.read_text(), variant != "delay", variant != "skid")
            elif module == "AxiInbox":
                text, children = inbox(path.read_text())
            else:
                continue
            path.write_text(text)
            graph[name] = children
            graph.update({v: {} for v in children.values()})
    return case, args, graph, links, stats
