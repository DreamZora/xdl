"""Cross-check routed HX1K register-to-RAM switch chains with both table columns."""
from collections import Counter
from decimal import Decimal
from hashlib import sha256
import json
import re

from xumi_tools.coverage import require
from .sources import SPEC


def kind(src, dst):
    """Only switch families present on these write nets. Reject unknown wires."""
    if dst.startswith(("sp4_", "span4_")):
        if src.startswith(("sp12_", "span12_")):
            return "Sp12to4"
        if src.startswith("span4_"):
            return "IoSpan4Mux"
        return "Span4Mux_h4" if dst.startswith("sp4_h_") else "Span4Mux_v4"
    if dst.startswith(("sp12_", "span12_")):
        return "Span12Mux_h12" if dst.startswith("sp12_h_") else "Span12Mux_v12"
    if dst.startswith("local_"):
        return "LocalMux"
    if re.fullmatch(r"lutff_\d+:in_\d", dst):
        return "InMux"
    if re.fullmatch(r"lutff_\d+:in_\d_lut", dst):
        return "permutation"
    if re.fullmatch(r"lutff_\d+:in_3_lut", src) and dst == src.split(":")[0]+":out":
        return "LUT3toO"
    if dst.startswith(("ram:WADDR_", "ram:WDATA_")):
        return "InMux"
    require(dst == "ram:WCLKE", f"unsupported write switch {src} -> {dst}")
    return "CEMux"


def chain(routing, site, pin):
    """Recover the selected branch only. Coordinates in a pip name are its switch location."""
    parts = routing.split(";")
    require(len(parts) % 3 == 0, "malformed route")
    parent = {}
    for node, pip, strength in zip(parts[::3], parts[1::3], parts[2::3]):
        x, y, wire = node.split("/")
        key = ".".join((x[1:], y[1:], wire))
        require(key not in parent and strength == "1", "duplicate or invalid wire")
        if not pip:
            parent[key] = None
            continue
        src, dst = pip.split("/", 2)[-1].split(".->.")
        require(dst == key, "wrong switch destination")
        parent[key] = src
    end, = [key for key in parent if key.endswith(".ram:"+pin)]
    path = []
    while True:
        require(end in parent, "broken route")
        path.append(end)
        end = parent.pop(end)
        if end is None:
            break
    x, y, lc = re.fullmatch(r"X(\d+)/Y(\d+)/lc(\d+)", site).groups()
    require(path[-1] == f"{x}.{y}.lutff_{lc}:out", "wrong launch site")
    path.reverse()
    return path


def write_paths(module, result, model, ram):
    nets = {}
    for net in module["netnames"].values():
        if route := net["attributes"].get("ROUTING"):
            bit, = net["bits"]
            require(bit not in nets, "ambiguous routed net")
            nets[bit] = route
    q = min(Decimal(v[0]) for v in model["clk_q_ps"])
    cells, db = module["cells"], model["mux_ps"]
    data, counts = {}, Counter()
    for row in result["paths"]:
        if not row["end"].startswith(ram["instance"]+"/W"):
            continue
        src, port = row["start"].split("/")
        pin = row["end"].split("/")[1]
        bit, = cells[ram["instance"]]["connections"][pin]
        require(cells[src]["connections"][port] == [bit] and len(row["steps"]) == 1,
                "write path is not direct")
        path = chain(nets[bit], cells[src]["attributes"]["NEXTPNR_BEL"], pin)
        switches = [kind(a.split(".")[-1], b.split(".")[-1]) for a, b in zip(path, path[1:])]
        counts.update(switches)
        # A LUT input permutation has no independent characterization here.
        timed = [k for k in switches if k != "permutation"]
        # Reproduce the integer-ps maximum at each switch before using any min column.
        late = sum(int(max(Decimal(v[2]) for v in db[k])) for k in timed)
        require(late == row["steps"][0][1], "switch maximum differs from SDF")
        early = sum(min(Decimal(v[0]) for v in db[k]) for k in timed)
        demand = SPEC["max_skew_ps"] + Decimal(row["ram_hold_requirement_ps"]) - q
        data[pin] = dict(route=path, switches=switches, sdf_ps=late, min_sum_ps=str(early),
                         required_ps=str(demand), delta_ps=str(early-demand))
    require(len(data) == 25, "wrong routed write count")
    groups = {}
    for bus in ("WADDR", "WDATA", "WCLKE"):
        pins = sorted(pin for pin in data if pin.startswith(bus))
        worst = min(pins, key=lambda p: Decimal(data[p]["delta_ps"]))
        groups[bus] = dict(count=len(pins), pin=worst, **data[worst])
    return dict(switches=dict(counts), groups=groups, signed_off=False,
                all_paths_sha256=sha256(json.dumps(data, sort_keys=True).encode()).hexdigest())
