"""Recheck two real consumers of the optional AXI4-Lite inbox."""
import json
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from experiments.axi_lite.protocol import structural_ports
from experiments.axi_lite.replay import simulation
from experiments.interconnect import generate, replay, traffic
from experiments.interconnect.model import Fabric
from experiments.mcu import bridge
from experiments.mcu.replay import leaf
from experiments.stage5.runner import edit
from experiments.stage6a.oracle import vectors_text
from experiments.stage7a.runner import check_ports, invoke, success
from experiments.syntax.check import simulate
from experiments.syntax.verify_rtl import ROOT, run, write_dut, yosys_read

HERE = Path(__file__).resolve().parent
XUMI = ROOT / "target/release/xumi"


def prepare(work, name):
    """Keep the old programs executable alongside both logical roots."""
    if name == "bridge":
        ports, _, links = leaf(work, bridge)
        top = "apb_bridge.xum"
        shutil.copy(HERE / top, work)
        libs = []
        rows, events = bridge.suite()
        if vectors_text(SimpleNamespace(vectors=rows[:13])) != (HERE / "short.jsonl").read_text():
            raise ValueError("stale bridge example")
    else:
        generate.materialize(work, "dual")
        ports, _, links = replay.design("dual")
        top = "dual_fabric.xum"
        body = edit((work / "Fabric.xum").read_text(), "module Fabric(", "module dual_fabric(")
        (work / top).write_text("import io.axi_lite\n\n" + body.replace(" = AxiInbox(", " = axi_lite.inbox("))
        libs = ["--lib", "BusGrant.xum"]
        rows, events = traffic.suite("dual")
    old = [XUMI, ports.name + ".xum", *libs, "--lib", "AxiInbox.xum"]
    new = [XUMI, top, *libs]
    shutil.copytree(HERE / "lib", work / "lib")
    shutil.copytree(work / "lib", work / "v1")
    original = edit((work / "AxiInbox.xum").read_text(), "module AxiInbox(", "module inbox(")
    (work / "v1/io/inbox.xum").write_text(original)
    (work / "vectors.jsonl").write_text(vectors_text(SimpleNamespace(vectors=rows)))
    return old, new, ports, links, rows, events


def hardware(work, cmd, kind, ports, links, rows):
    output = success(invoke(work, cmd, "--emit", kind))
    if kind in ("sv", "v"):
        write_dut(work, output, kind)
        simulate(work, ports, rows, kind)
        read = yosys_read(kind)
    else:
        (work / "dut.il").write_text(output)
        read = "read_rtlil dut.il"
    run(work, "yosys", "-q", "-p",
        f"{read}; hierarchy -check -top {ports.name}; proc; check -assert; "
        f"synth -top {ports.name} -flatten -noabc; check -assert; scc -expect 0; "
        "write_json cells.json; write_verilog -noattr flat.v")
    unit = json.loads((work / "cells.json").read_text())["modules"][ports.name]
    check_ports(unit, ports.inputs, ports.outputs)
    paths = structural_ports(unit, links)
    write_dut(work, (work / "flat.v").read_text(), "v")
    simulate(work, ports, rows, "v")
    return dict(cells=len(unit["cells"]), **paths)


def reject(work, cmd, marker, *options):
    result = invoke(work, cmd, *options)
    if result.returncode != 1 or marker not in result.stderr:
        raise ValueError(f"expected {marker}: {result.stderr}")
    return result.stderr.split(" inputs=")[0].strip()


def write_first(work, name, cmd, ports, links):
    """After reset offer an entire write and read together. Drain both."""
    if name == "bridge":
        model = bridge.Bridge()
        reset = model.step(bridge.IDLE | bridge.RESET)
        model.prefer_write = True
        request = dict(awvalid=1, awaddr=bridge.DATA, awprot=2, wvalid=1, wstrb=15,
                       wdata=42, arvalid=1, araddr=bridge.DATA, arprot=4)
        schedule = [request, *bridge._service("b", hold=2), *bridge._service("r", 42)]
        rows = [reset, *(model.step(bridge.IDLE | pins) for pins in schedule)]
        if not rows[2][1]["pwrite"] or bridge.check_apb(rows)["reads"] != 1:
            raise ValueError("expected write before read")
    else:
        model = Fabric(*traffic.CASES["dual"])
        idle = dict.fromkeys(model.inputs, 0)
        reset = model.step(idle | dict(rst=1))
        model.prefer_write[0] = True
        wr = traffic.Transfer(0, True, 0x1000, 2, 7)
        rd = traffic.Transfer(0, False, 0x1000, 2, 8)
        request = {}, {}
        wr.offer(request)
        rd.offer(request)
        rows = [reset, *(model.step(idle | pins)
                         for pins, _ in [request, *wr.service(delay=2), *rd.service()])]
        if not rows[2][1]["s2_awvalid"] or not rows[-1][1]["m0_arready"]:
            raise ValueError("expected write before read")
    (work / "vectors.jsonl").write_text(vectors_text(SimpleNamespace(vectors=rows)))
    simulation(work, cmd, "interpreter", rows)
    return dict(samples=len(rows), hardware=outputs(work, cmd, ports, links, rows))


def outputs(work, cmd, ports, links, rows):
    return {k: hardware(work, cmd, k, ports, links, rows) for k in ("v", "sv", "rtlil", "gates")}


def check(work, name):
    old, new, ports, links, rows, events = prepare(work, name)
    v1 = [*new, "--library-root", "v1"]
    v2 = [*new, "--library-root", "lib"]

    def audit(cmd):
        actual = simulation(work, cmd, "interpreter", rows)
        observed = bridge.audit(actual) if name == "bridge" else traffic.audit("dual", actual)
        if observed != events:
            raise ValueError(f"{name}: incomplete or incorrect handshake trace")

    audit(old)
    result = dict(events=events, original=outputs(work, old, ports, links, rows))
    ports.name = Path(new[1]).stem
    errors = result["rejections"] = {}
    errors["missing"] = reject(work, new, "E_IMPORT: unbound library io.axi_lite")
    errors["ambiguous"] = reject(work, v1, "E_LIBRARY: ambiguous", "--library-root", "lib")
    audit(v1)
    success(invoke(work, v1, "--emit", "map", "-o", "v1.json"))
    errors["upgrade"] = reject(work, v2, "E_STALE_MAP", "--verify-map", "v1.json")
    success(invoke(work, v2, "--emit", "map", "-o", "v2.json"))
    mapping = json.loads((work / "v2.json").read_text())
    instances = mapping["definitions"][ports.name]["instances"]
    expected = ["box"] if name == "bridge" else ["box0", "box1"]
    for inst in expected:
        unit = mapping["definitions"][instances[inst]["definition"]]
        if unit["source"] != "lib/io/inbox.xum" or unit["parameters"] != {"FIRST": 1}:
            raise ValueError(f"{name}.{inst}: wrong version or policy")
    audit(v2)
    result["candidate"] = outputs(work, v2, ports, links, rows)

    inbox = work / "lib/io/inbox.xum"
    source = inbox.read_text()
    prefix = "" if name == "bridge" else "m0_"
    for label, before, after, pin, sample, want, got in (
        ("free_blocked", "return_write & bready", "return_write", "awready",
         11 if name == "bridge" else 30, 0, 1),
        ("swallow", "drive rresp = return_read ? code : 0", "drive rresp = 0", "rresp",
         56 if name == "bridge" else 17, 2, 0),
    ):
        inbox.write_text(edit(source, before, after))
        marker = (f"E_MISMATCH: sample {sample} phase=after signal={prefix}{pin} "
                  f"expected={want} actual={got} ")
        errors[label] = reject(work, v2, marker, "--sim", "vectors.jsonl")
    inbox.write_text(source)
    success(invoke(work, v2, "--verify-map", "v2.json"))

    caller = work / new[1]
    text = caller.read_text()
    for policy in (3, 2):
        caller.write_text(text.replace("axi_lite.inbox(", f"axi_lite.inbox[FIRST = {policy}]("))
        if policy == 3:
            errors["policy"] = reject(work, v2, "E_CONSTRAINT: FIRST <= 2")
    result["write_first"] = write_first(work, name, v2, ports, links)
    caller.write_text(text)
    (work / "vectors.jsonl").write_text(vectors_text(SimpleNamespace(vectors=rows)))
    audit(v2)
    errors["rollback"] = reject(work, v1, "E_STALE_MAP", "--verify-map", "v2.json")
    success(invoke(work, v1, "--verify-map", "v1.json"))
    audit(v1)
    return result


if __name__ == "__main__":
    report = {"tools": [run(ROOT, *args).splitlines()[0]
                        for args in [(XUMI, "--version"), ("iverilog", "-V"), ("yosys", "-V")]]}
    for name in ("bridge", "fabric"):
        with TemporaryDirectory() as tmp:
            report[name] = check(Path(tmp), name)
    print(json.dumps(report, indent=2, sort_keys=True))
