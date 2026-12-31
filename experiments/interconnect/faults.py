"""Mutate real Xumi while keeping every independent expected pin unchanged."""
from dataclasses import dataclass
import json
from types import SimpleNamespace

from ..axi_lite.faults import decoded_failure
from ..axi_lite.protocol import structural_ports
from ..axi_lite.replay import synth
from ..stage5.runner import edit
from ..stage6a.oracle import vectors_text
from ..stage7a.runner import invoke, success
from ..syntax.check import simulate
from ..syntax.verify_rtl import ToolFailure, write_dut
from .replay import binding_check, design, prepare, vectors


@dataclass(frozen=True)
class Fault:
    old: str
    new: str
    sample: int
    pin: str
    actual: int
    binding: str = ""


FAULTS = {
    "dual": {
        "address": Fault("awaddr = m0_awaddr,", "awaddr = m0_araddr,", 6, "m0_bvalid", 1,
                         "Fabric.box0.awaddr expected Fabric.m0_awaddr"),
        "owner": Fault("issue ? arb.take1 : owner", "issue ? !arb.take1 : owner", 17, "m0_rvalid", 0),
        "rom_end": Fault("choose_addr < 2147483904)  // ROM",
                         "choose_addr < 2147483903)  // ROM", 153, "m1_rvalid", 1),
        "default": Fault("miss ? 3 :", "miss ? 0 :", 68, "m1_rresp", 0),
        "priority": Fault("MODE = 1", "MODE = 2", 200, "s2_awvalid", 1),
        "w_stall": Fault("!target_wready", "!target_awready", 7, "s2_wvalid", 0),
        "b_ready": Fault("m1_bready : m0_bready", "m0_bready : m1_bready", 32, "m0_bvalid", 1),
        "error": Fault("writing ? target_bresp : target_rresp",
                       "writing ? target_bresp : 0", 17, "m0_rresp", 0),
        "ar_path": Fault("s2_arvalid = route2 & send_ar",
                         "s2_arvalid = route2 & send_ar & s2_arready", 11, "s2_arvalid", 0),
    },
    "cpu": {
        "core_address": Fault("m0_awaddr = core.awaddr,", "m0_awaddr = core.araddr,",
                              34, "m0_bvalid", 1, "CoreFabric.fabric.m0_awaddr expected CoreFabric.core.awaddr"),
        "fetch": Fault("rdata = fabric.m0_rdata,", "rdata = fabric.m1_rdata,", 9, "retire", 0,
                       "CoreFabric.core.rdata expected CoreFabric.fabric.m0_rdata"),
    },
    "banks48": {
        "swap": Fault("s0_rdata = b0.rdata", "s0_rdata = b1.rdata", 495, "m0_rdata", 0,
                      "BankFabric.fabric.s0_rdata expected BankFabric.b0.rdata"),
        "neighbor": Fault("awaddr = fabric.s0_awaddr", "awaddr = fabric.s1_awaddr",
                          735, "m0_bresp", 0, "BankFabric.b0.awaddr expected BankFabric.fabric.s0_awaddr"),
    },
}


def mutations(work, name, binaries):
    ports, _, links = design(name)
    args, _ = prepare(work, name)
    source = work / args[0]
    original = source.read_text()
    command = [binaries["interpreter"], *args]
    clean = success(invoke(work, command, "--emit", "map"))
    (work / "saved.map").write_text(clean)
    rows, _ = vectors(name)
    results = {}
    for key, fault in FAULTS[name].items():
        modified = edit(original, fault.old, fault.new)
        if key == "swap":
            modified = edit(modified, "s1_rdata = b1.rdata", "s1_rdata = b0.rdata")
        source.write_text(modified)
        n, pin = fault.sample, fault.pin
        prefix = rows[:n]
        want = prefix[-1][1][pin]
        if want == fault.actual:
            raise ValueError(f"{key}: mutation invisible")
        (work / "fault.jsonl").write_text(vectors_text(SimpleNamespace(vectors=prefix)))
        marker = (f"E_MISMATCH: sample {n} phase=after signal={pin} "
                  f"expected={want} actual={fault.actual} inputs=")
        for engine, binary in binaries.items():
            bad = invoke(work, [binary, *args], "--engine", engine, "--sim", "fault.jsonl")
            if (bad.returncode != 1 or len(bad.stdout.splitlines()) != n - 1
                    or marker not in bad.stderr or not bad.stderr.startswith(source.name + ":")):
                raise ValueError(f"{engine} {key}: expected {marker}, got {bad.stderr[:300]}")
        line = original[:original.index(fault.old)].count("\n") + 1
        result = dict(sample=n, phase="after", signal=pin, expected=want, actual=fault.actual,
                      injected_at=f"{source.name}:{line}")
        stale = invoke(work, command, "--verify-map", "saved.map")
        if stale.returncode != 1 or stale.stdout or "E_STALE_MAP" not in stale.stderr:
            raise ValueError(f"{key}: expected stale mapping, got {stale.stderr[:200]}")
        result["stale"] = stale.stderr.strip()
        if fault.binding:
            mapping = json.loads(success(invoke(work, command, "--emit", "map")))
            result["binding"] = decoded_failure(lambda: binding_check(name, mapping), fault.binding)

        width = ports.outputs[pin]
        expected = (f"sample {n}: {pin}={fault.actual:0{width}b} "
                    f"expected_{pin}={want:0{width}b} inputs=")
        for target in ("sv", "v"):
            write_dut(work, success(invoke(work, command, "--emit", target)), target)
            try:
                simulate(work, ports, prefix, target)
            except ToolFailure as exc:
                if exc.tool != "vvp" or exc.code != 1 or expected not in str(exc):
                    raise
            else:
                raise ValueError(f"{key}: {target} missed {expected}")
            if key == "ar_path":
                module = synth(work, target, ports.name)
                result[target] = decoded_failure(lambda: structural_ports(module, links),
                                                 "s2_arready[0] -> s2_arvalid[0]")
        results[key] = result
        source.write_text(original)
    success(invoke(work, command, "--verify-map", "saved.map"))
    return results
