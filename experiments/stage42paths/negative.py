"""Reroute without a user clock target, and independently damage one timing endpoint."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..stage33b.__main__ import run
from . import compare, expected, require
from .flow import counts, ecp, paths, timing


def clock(command, report):
    freq, = report["fmax"].values()
    if "--freq" not in command:
        raise ValueError("unconstrained")
    target = int(command[command.index("--freq")+1])
    require(freq["constraint"] == target == 25, "wrong clock")
    require(freq["achieved"] >= target, "timing violation")


def omit_clock(work, name, route):
    require(route[-2:] == ["--freq", "25"], "missing baseline clock")
    command = route[:-2]
    if name == "hx1k":
        command += ["--pcf", "pins.pcf", "--json", "mapped.json"]
    else:
        command += ["--json", "ecp5.json"]
    run(work, *command, "--report", name+".default.json", log=name+".default.log")
    report = json.loads((work/(name+".default.json")).read_bytes())
    frequency, = report["fmax"].values()
    require(frequency["achieved"] >= frequency["constraint"] == 12, "different tool default")
    try:
        clock(command, report)
    except ValueError as e:
        require(str(e) == "unconstrained", e)
        return dict(status=str(e), implicit_mhz=frequency["constraint"],
                    period_ps=round(1e6/frequency["achieved"]))
    raise ValueError("implicit clock was accepted")


def drop_hx(work):
    """Remove the falling-input setup arc for delayed[0], with the real Fmax intact."""
    cells = ecp.top(work/"routed.json", "top")["cells"]
    sink = cells["delayed[0]$sb_io"]["connections"]["D_OUT_0"]
    cell, = [k for k, v in cells.items()
             if v["type"] == "ICESTORM_LC" and v["connections"]["O"] == sink]
    with TemporaryDirectory() as tmp:
        scratch = Path(tmp)
        for name in ("timing.json", "routed.json", "raw.v", "data.hex"):
            (scratch/name).write_bytes((work/name).read_bytes())
        lines = (work/"delay.sdf").read_text().splitlines()
        start = lines.index("    (INSTANCE "+cell+")")
        index = next(i for i in range(start, len(lines)) if "(SETUPHOLD (negedge I0)" in lines[i])
        require(not any("(INSTANCE " in ln for ln in lines[start+1:index]), "wrong instance")
        lines.pop(index)
        (scratch/"delay.sdf").write_text("\n".join(lines)+"\n")
        try:
            paths.report(scratch)
        except ValueError as e:
            require(str(e) == "missing setup", e)
            return dict(bit=0, status="incomplete", diagnostic=str(e))
    raise ValueError("incomplete SDF passed")


def drop_ecp(work):
    routed = ecp.top(work/"ecp5.routed.json", "top")
    report = json.loads((work/"ecp5.timing.json").read_bytes())
    q = routed["ports"]["delayed"]["bits"][0]
    cell, = [k for k, v in routed["cells"].items()
             if v["type"] == "TRELLIS_FF" and v["connections"]["Q"] == [q]]
    (net, dst), = [(n, d) for n in report["detailed_net_timings"] for d in n["endpoints"]
                if d["cell"] == cell and d["port"] in ("DI", "M")]
    net["endpoints"].remove(dst)
    try:
        timing(routed, report, counts(work, "ecp5"))
    except ValueError as e:
        require(str(e) == "missing downstream timing path", e)
        return dict(bit=0, status="incomplete", diagnostic=str(e))
    raise ValueError("incomplete endpoint report passed")


def faults(base, hx, ecp_route):
    work = base/"8-default_sv-edited"
    result = {}
    for target, cmd, filename, fault in (
            ("hx1k", hx, "timing.json", drop_hx),
            ("ecp5", ecp_route, "ecp5.timing.json", drop_ecp)):
        clock(cmd, json.loads((work/filename).read_bytes()))
        result[target] = dict(clock=omit_clock(work, target, cmd), endpoint=fault(work))
    stale = (base/"256-forward_il-original/chip.log").read_text()
    try:
        compare(stale, expected(256, "edited")[1], "stale")
    except ValueError as e:
        require("expected 2 S 0000000000000000 0000000000000000, got 2 S 0101101010010001" in str(e), e)
        return dict(result, stale_bitstream=str(e))
    raise ValueError("old bitstream accepted with edited image")
