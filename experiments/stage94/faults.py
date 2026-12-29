"""Inject wiring faults at Trial's inputs while retaining the public oracle."""
from itertools import islice
from pathlib import Path
import re
import subprocess

from .check import bench, check, run
from .spec import ARRAY, MAC, cases, pack


# Pinned first discrepancies: design, step, phase, port, expected and faulty bits.
FAULTS = {
    "fifo_drop_replacement": ("fifo2", 8, "post", "dout", 49148, 100027),
    "arb_false_ready": ("arb1", 2, "pre", "grant", 2, 1),
    "arb_swap_requests": ("arb1", 1, "pre", "grant", 2, 1),
    "mac_unsigned_xa": ("mac1", 7, "post", "dout", 16, 2032),
    "mac_late_valid": ("mac1", 2, "post", "vo", 1, 0),
    "cdc_lost_ready": ("cdc", 30, "post", "vo", 0, 1),
    "array_column_major": ("array1", 1, "pre", "total", 1, 0),
    "array_column_alias": ("array1", 35, "pre", "picked", 0, 98 * (1 + 128 + 128**2)),
    "array_drop_last_b": ("array1", 9, "pre", "total", 1 << 28, 0),
    "bus_address_alias": ("bus1", 211, "pre", "err", 1, 0),
    "bus_swap_controls": ("bus1", 1, "pre", "ack", 0, 1),
}


def injector(name, first_drive):
    delayed = 0

    def alter(key, step, inputs, before, after):
        nonlocal delayed
        pins = inputs.copy()
        if name == "fifo_drop_replacement":
            if step == 6:  # Three occupied slots, first simultaneous push and pop.
                pins["vi"] = 0
        elif name == "arb_false_ready":
            pins["ro"] = 1
        elif name == "arb_swap_requests":
            req = inputs["req"]
            pins["req"] = (req & ~3) | ((req & 1) << 1) | ((req & 2) >> 1)
        elif name == "mac_unsigned_xa":
            w, _, _ = MAC[key]
            if inputs["xa"] >> (w - 1):
                # Unsigned xa adds 2**w * signed(xb) to the sum. Bias wrap
                # cannot affect the low w+2 bits selected after shifting.
                xb = inputs["xb"]
                signed_b = xb - (1 << w) if xb >> (w - 1) else xb
                pins["bias"] = (inputs["bias"] + (signed_b << w)) % (1 << (2*w + 1))
        elif name == "mac_late_valid":
            pins["vi"] = delayed
            if inputs["rst"]:
                delayed = 0
            elif inputs["en"]:
                delayed = inputs["vi"]
        elif name == "cdc_lost_ready":
            if step == 30:  # Receiver accepts; the bridge misses the handshake.
                pins["ro"] = 0
        elif name == "array_column_major":
            _, c = ARRAY[key]
            pins["rhs"] = pack(3, ((inputs["rhs"] >> (3*(k*c + j))) & 7
                                   for j in range(c) for k in range(2)))
        elif name == "array_column_alias":
            if inputs["col"] >= ARRAY[key][1]:
                pins["col"] = 0
        elif name == "array_drop_last_b":
            pins["rhs"] &= (1 << (6*ARRAY[key][1] - 3)) - 1
        elif name == "bus_address_alias":
            pins["addr"] &= 0x7f
        elif name == "bus_swap_controls":
            pins["wr"], pins["allow"] = inputs["allow"], inputs["wr"]
        else:
            raise ValueError(name)
        if not first_drive and pins != inputs:
            first_drive.update(step=step, original=inputs, injected=pins)
        return pins

    return alter


def duplicate_delivery(path):
    """Continue past the first mismatch and count handshakes on the receiver side."""
    alter = injector("cdc_lost_ready", {})
    tb = ["""module receiver;
    reg clk_src, clk_dst, vi, ro, rst_n;
    wire ri, vo;
    Trial uut(.*);
    task tick(input integer i, input src, dst, reset_n, valid, bridge_ro, receiver_ro);
        {rst_n, vi, ro} = {reset_n, valid, bridge_ro};
        #2;
        if (src && vi && ri) $display("send %0d", i);
        if (dst && vo && receiver_ro) $display("receive %0d", i);
        {clk_src, clk_dst} <= {src, dst};
        #2; {clk_src, clk_dst} = 0;
        #1;
    endtask
    initial begin
        rst_n = 1; {clk_src, clk_dst} = 0; #1;"""]
    for i, (inputs, before, after) in enumerate(islice(cases("cdc"), 41)):
        pins = alter("cdc", i, inputs, before, after)
        tb.append(f"tick({i}, {pins['clk_src']}, {pins['clk_dst']}, {pins['rst_n']}, "
                  f"{pins['vi']}, {pins['ro']}, {inputs['ro']});")
    tb.append("end\nendmodule")
    (path / "receiver.sv").write_text("\n".join(tb) + "\n")
    run(path, "iverilog", "-g2012", "-s", "receiver", "-o", "observe", "dut.sv", "receiver.sv")
    events = run(path, "vvp", "observe").splitlines()
    if events != ["send 16", "receive 30", "receive 40"]:
        raise ValueError(f"cdc_lost_ready: expected a duplicate delivery, got {events}")
    return events


def faults(work: Path, designs: Path) -> dict:
    """Run clean, injected and restored stimuli against the same compiled DUT."""
    results = {}
    for name, (key, *expected) in FAULTS.items():
        path = work / name
        path.mkdir()
        count = check(path, designs / f"{key}.sv", key)["steps"]
        (path / "stim.hex").rename(path / "clean.hex")
        first_drive = {}
        bench(path, key, alter=injector(name, first_drive))
        result = subprocess.run(["vvp", "sim"], cwd=path, text=True, timeout=90,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        (path / "fault.log").write_text(result.stdout)
        match = re.search(rf"^FATAL: tb\.sv:(\d+): {key} step=(\d+) (pre|post)\.(\w+) "
                          r"expected=([0-9a-fA-F]+) actual=([0-9a-fA-F]+)$",
                          result.stdout, re.MULTILINE)
        if result.returncode != 1 or not match:
            raise RuntimeError(f"{name}: vvp returned {result.returncode}: {result.stdout[-800:]}")
        line, step, phase, signal, good, bad = match.groups()
        observed = [int(step), phase, signal, int(good, 16), int(bad, 16)]
        if observed != expected:
            raise ValueError(f"{name}: expected first difference {expected}, got {observed}")
        statement = (path / "tb.sv").read_text().splitlines()[int(line) - 1]
        column = statement.index("$fatal") + 1

        (path / "stim.hex").rename(path / "fault.hex")
        (path / "clean.hex").rename(path / "stim.hex")
        if f"PASS {key} {count}" not in run(path, "vvp", "sim"):
            raise RuntimeError(f"{name}: restored stimulus failed")
        results[name] = dict(key=key, fault=name, first_drive=first_drive,
                             step=int(step), phase=phase, signal=signal,
                             expected=int(good, 16), actual=int(bad, 16),
                             instance="testbench.uut", check=f"tb.sv:{line}:{column}",
                             restored_steps=count)
        if name == "cdc_lost_ready":
            results[name]["events"] = duplicate_delivery(path)
    return results
