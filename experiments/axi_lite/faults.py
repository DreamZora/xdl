"""Break the design in a temporary directory, never the expected vectors."""
from dataclasses import dataclass
import json
from types import SimpleNamespace

from ..stage5.runner import edit
from ..stage6a.oracle import vectors_text
from ..stage7a.runner import invoke, success
from ..syntax.check import simulate
from ..syntax.verify_rtl import ToolFailure, write_dut
from . import cpu, live, protocol
from .replay import TOPS, prepare, synth, wiring


@dataclass(frozen=True)
class Fault:
    unit: str
    old: str
    new: str
    sample: int
    pin: str
    actual: int
    phase: str = "after"
    # Expected local transaction in the CPU schedule, including instruction fetches.
    transaction: int = 0


FAULTS = {
    "AxiBridge": {
        "wait_ready": Fault("AxiBridge", "drive wvalid = send_w",
                            "drive wvalid = send_w & wready", 2, "wvalid", 0),
        "drop_w": Fault("AxiBridge", "send_w & !wready", "send_w & !awready", 3, "wvalid", 0),
        "lose_bresp": Fault("AxiBridge", "(from_b & (bresp != 0))", "0",
                            47, "rsp_error", 0, "before"),
        "lose_rresp": Fault("AxiBridge", "(from_r & (rresp != 0))", "0",
                            50, "rsp_error", 0, "before"),
    },
    "AxiDevice": {
        "early_b": Fault("AxiDevice", "drive bvalid = pending_b",
                         "drive bvalid = pending_b | have_w", 10, "bvalid", 1),
        "mispaired_w": Fault("AxiDevice", "have_w ? saved_word : wdata", "wdata",
                             12, "image", 0xBABB0BDD),
    },
    "AxiLoop": {
        "repeat_effect": Fault("AxiDevice", "(update | clear) ? count",
                               "(update | clear | (pending_r & !rready & (reply != 0))) ? count",
                               39, "effects", 5),
        "widen_clear": Fault("AxiBridge", "(!destructive | word_ok)", "lanes_ok",
                             17, "rsp_valid", 0),
    },
    "CoreAxi": {
        "skip_x0": Fault("Core32", "(memory ? Phase.Access : Phase.Writeback)",
                         "((memory & !(load & (dec.rd == 0))) ? Phase.Access : Phase.Writeback)",
                         96, "retire", 1, transaction=13),
        "repeat_ar": Fault("AxiBridge", "(send_ar & !arready)",
                           "(send_ar & (!arready | (address == 4100)))",
                           98, "arvalid", 1, transaction=13),
        "swallow_slverr": Fault("AxiBridge", "(from_r & (rresp != 0))", "0",
                                141, "retire", 1, transaction=17),
    },
}


def decoded_failure(fn, marker):
    try:
        fn()
    except ValueError as exc:
        if marker in str(exc):
            return str(exc)
        raise
    raise ValueError(f"failed to detect {marker}")


def connections(work, binaries):
    commands, _, _ = prepare(work, "AxiLoop", binaries)
    command = commands["interpreter"]
    top = work / "AxiLoop.xdl"
    source = top.read_text()
    errors = {}
    for old, new, detail in (
        ("awvalid = bridge.awvalid,", "", 'E_PORT: device missing inputs ["awvalid"]'),
        ("awvalid = bridge.awvalid", "awready = bridge.awvalid", "E_PORT: AxiDevice has no input awready"),
        ("wstrb = bridge.wstrb", "wstrb = bridge.wdata", "E_TYPE: expected Uint(4), got Uint(32)"),
    ):
        top.write_text(edit(source, old, new))
        bad = invoke(work, command, "--emit", "map")
        if (bad.returncode != 1 or bad.stdout or not bad.stderr.startswith("AxiLoop.xdl:")
                or not all(s in bad.stderr for s in ("AxiLoop.device", "AxiDevice.xdl:", detail))):
            raise ValueError(f"{old}: unexpected diagnostic {bad.stderr}")
        errors[old] = bad.stderr.strip()

    # Both address ports have the same width, so the HDL is still well typed.
    top.write_text(edit(source, "awaddr = bridge.awaddr", "awaddr = bridge.araddr"))
    wrong = json.loads(success(invoke(work, command, "--emit", "map")))
    errors["address"] = decoded_failure(lambda: wiring(wrong),
                                        "AxiLoop.device.awaddr expected AxiLoop.bridge.awaddr")
    top.write_text(source)
    return errors


def monitor(work, command, rows, name):
    # Let one more edge through so a wrong VALID can actually transfer.
    path = work / "unchecked.jsonl"
    path.write_text(vectors_text(SimpleNamespace(vectors=rows), checks=False))
    raw = success(invoke(work, command, "--sim", path.name))
    results = list(map(json.loads, raw.splitlines()))
    if results.pop() != dict(samples=len(rows), checked=0, status="ok", engine="interpreter"):
        raise ValueError("incomplete fault observation")
    trace = [(row[0], record["after"], record["before"])
             for row, record in zip(rows, results, strict=True)]
    marker = ("sample 11 bvalid: no prior aw handshake" if name == "early_b" else
              "sample 99 arvalid: repeated ar before response")
    return decoded_failure(lambda: protocol.check(trace, single=name == "repeat_ar"), marker)


def mutations(work, top, binaries):
    commands, _, ports = prepare(work, top, binaries)
    command = commands["interpreter"]
    rows = list(TOPS[top][0].vectors())
    results = {}
    for name, fault in FAULTS[top].items():
        path = work / f"{fault.unit}.xdl"
        original = path.read_text()
        modified = edit(original, fault.old, fault.new)
        path.write_text(modified)
        n, pin = fault.sample, fault.pin
        prefix = rows[:n]
        want = prefix[-1][1 if fault.phase == "after" else 2][pin]
        marker = (f"E_MISMATCH: sample {n} phase={fault.phase} signal={pin} "
                  f"expected={want} actual={fault.actual} inputs=")
        (work / "fault.jsonl").write_text(vectors_text(SimpleNamespace(vectors=prefix)))
        for engine, args in commands.items():
            bad = invoke(work, args, "--engine", engine, "--sim", "fault.jsonl")
            if (bad.returncode != 1 or len(bad.stdout.splitlines()) != n - 1
                    or marker not in bad.stderr or not bad.stderr.startswith(top + ".xdl:")):
                raise ValueError(f"{engine} {name}: expected {marker}, got {bad.stderr[:350]}")
        line = original[:original.index(fault.old)].count("\n") + 1
        result = dict(sample=n, phase=fault.phase, signal=pin, expected=want, actual=fault.actual,
                      injected_at=f"{path.name}:{line}")
        mapping = json.loads(success(invoke(work, command, "--emit", "map")))
        output = mapping["definitions"][top]["signals"][pin]["drivers"]["drive"]
        result["observed_at"] = dict(file=top + ".xdl", references=output["references"],
                                     source=output["source"])
        if fault.transaction:
            event = cpu.records()[fault.transaction - 1]
            result.update(transaction=fault.transaction, event=event)
        if name == "wait_ready":
            for engine, args in commands.items():
                result[engine] = decoded_failure(
                    lambda: live.replay(work, args, engine, live.paired),
                    "sample 8: no paired AW/W transfer")
        if name in ("early_b", "repeat_ar"):
            result["monitor"] = monitor(work, command, rows[:n+1], name)

        width = ports.outputs[pin]
        phase = "before" if fault.phase == "before" else "expected"
        mismatch = (f"sample {n}: {pin}={fault.actual:0{width}b} "
                    f"{phase}_{pin}={want:0{width}b} inputs=")
        for target in ("sv", "v"):
            write_dut(work, success(invoke(work, command, "--emit", target)), target)
            try:
                simulate(work, ports, prefix, target)
            except ToolFailure as exc:
                if exc.tool != "vvp" or exc.code != 1 or mismatch not in str(exc):
                    raise
            else:
                raise ValueError(f"{name}: {target} missed {mismatch}")
            if name == "wait_ready":
                module = synth(work, target, top)
                result[target] = decoded_failure(lambda: protocol.structural(module, master=True),
                                                 "wready[0] -> wvalid[0]")
        results[name] = result
        path.write_text(original)
    return results
