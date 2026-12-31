"""Independent schedule for a forwarding RAM with active-high per-bit enables."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path

from xumi_tools.coverage import decode, require
from xumi_tools.replay.writes import compare_masked_writes
from ..evidence import read_bytes
from ..ram_evidence import approved_package
from ..stage36a.oracle import FULL, image
from ..stage60ram import cycles
from ..stage66replay import packed, split

HERE = Path(__file__).resolve().parent
ARCHIVE_REVISION = "dd923c3f44bfa2dc5e15a2881e3f02e7e6ff96e1745cbfc30bee316a81643c9c"
CASES = ("normal", "late", "swap", "zero", "repeat", "drop", "same_value")
INPUT = dict(rst=1, re=1, raddr=8, we=1, waddr=8, wdata=16, mask=16)
RAM = dict(RE=1, RCLKE=1, RADDR=11, WE=1, WCLKE=1, MASK=16, WADDR=11, WDATA=16)


def reference_report(stage):
    return decode(read_bytes(ARCHIVE_REVISION, f"experiments/{stage}/results.json"))


def check_forward(evidence):
    """Validate current lock separately; preserve all original hardware expectations."""
    original = reference_report("stage60ram")
    fields = ("counts", "cycles", "events", "artifacts", "inputs", "interpreter")
    require(evidence["files"] == approved_package()["files"], "different RAM package")
    require(evidence.keys() == {*fields, "files"} and all(evidence[k] == original[k] for k in fields),
            "changed stage 60 RAM or reference")
    return original["cases"]["MASK"]


def checksum(value):
    return sha256(json.dumps(value, separators=(",", ":"), sort_keys=True).encode()).hexdigest()


def merge(old, data, mask):
    return (old & ~mask) | (data & mask)


def schedule():
    workload = list(cycles())
    accepted, canceled, edges = [], [], []
    masks = Counter()
    for i, (name, pins, before, after) in enumerate(workload, 1):
        step = 3*i-1
        edges.append(step)
        if pins["we"]:
            entry = [step, pins["waddr"], pins["wdata"], pins["mask"]]
            if pins["rst"]:
                canceled.append(entry)
            else:
                accepted.append(entry)
                masks[pins["mask"].bit_count()] += 1
    require(len(edges) == 9546 and len(accepted) == 4420 and len(canceled) == 4, "changed workload")
    proof = dict(edges=len(edges), events=3*len(edges), canceled=canceled, accepted=len(accepted),
                 accepted_sha256=checksum(accepted), active_bits={str(k): n for k, n in masks.items()})
    return workload, edges, accepted, proof


def observe(workload, lines, edges, accepted, name):
    """Follow the actual clocked array, independently reconstruct both forwarding paths."""
    state, updates, sampled = image(), [], []
    waiting, raw, q, delayed = None, None, 0, 0
    first = None
    outputs = sha256()
    counts = Counter()
    scan = []
    for i, (line, (phase, pins, before, after)) in enumerate(zip(lines, workload, strict=True), 1):
        step = 3*i-1
        (rank, drive, qlo, dlo, samples, high, command, old, new, rdata, qhi, dhi,
         low, qfall, dfall) = line.split()
        require((rank, samples, high, low) == (str(i), str(i), "11", "00"), f"clock calendar {step}")
        sampled.append(step)
        require(all(int(v, 2) == pins[k] for k, v in split(drive, INPUT).items()), f"inputs {step}")
        fields = {k: int(v, 2) for k, v in split(command, RAM).items()}
        require(fields["RE"] == fields["WE"] == 1 and fields["RCLKE"] == pins["re"]
                and fields["RADDR"] == pins["raddr"] and fields["WADDR"] < 256, f"pins {step}")
        dest = fields["WADDR"]
        data = packed(fields["WDATA"])
        mask = (FULL ^ packed(fields["MASK"])) if fields["WCLKE"] else 0
        read = pins["raddr"]
        require(packed(int(old, 2)) == state[dest], f"old value {step}")
        require((int(qlo, 2), int(dlo, 2)) == (q, delayed), f"unstable held outputs {step}")
        if pins["re"]:
            raw = state[read]
            counts["block_reads"] += 1
            counts["block_collisions"] += int(bool(mask and dest == read))
        require(packed(int(rdata, 2)) == raw, f"wrong raw block output {step}")
        # Both bypasses precede every fault location. Neither can repair an
        # incorrectly stored word after the forwarding opportunity has passed.
        delayed = 0 if pins["rst"] else q
        if pins["rst"]:
            q = 0
        elif pins["re"]:
            q = raw
            if waiting and waiting[0] == read:
                q = merge(q, *waiting[1:])
                counts["prior_forward"] += 1
            if pins["we"] and pins["waddr"] == read and pins["mask"]:
                q = merge(q, pins["wdata"], pins["mask"])
                counts["current_forward"] += 1
        waiting = ((pins["waddr"], pins["wdata"], pins["mask"])
                   if pins["we"] and not pins["rst"] and pins["mask"] else None)
        if mask:
            updates.append([step, dest, data, mask])
            counts["at_reset"] += pins["rst"]
            counts["same_value"] += int((state[dest] ^ data) & mask == 0)
            state[dest] = merge(state[dest], data, mask)
        require(packed(int(new, 2)) == state[dest], f"wrong storage or untouched lane {step}")
        counts["preserved_bits"] += 16 - mask.bit_count()
        require((int(qhi, 2), int(dhi, 2)) == (q, delayed) and (qhi, dhi) == (qfall, dfall),
                f"forwarding mismatch {step}")
        for event, pair, expected in ((step-1, (qlo, dlo), before), (step, (qhi, dhi), after),
                                      (step+1, (qfall, dfall), after)):
            outputs.update(("".join(pair)+"\n").encode())
            if expected is None:
                require(event == 1, "unexpected unknown output")
                continue
            actual = dict(q=int(pair[0], 2), delayed=int(pair[1], 2))
            if expected != actual:
                counts["output_errors"] += 1
                if first is None:
                    first = dict(event=event, expected=expected, observed=actual)
        if phase == "final":
            scan.append([read, q])
    require(len(scan) == 256 and [v for _, v in sorted(scan)] == state, "final scan")
    check = compare_masked_writes(edges, accepted, updates, latency=1, depth=256,
                                  width=16, sampled_edges=sampled)
    require(check["status"] == ("matched" if name == "normal" else "failed"), f"wrong verdict {name}")
    if name == "normal":
        require(first is None, "nominal output error")
    result = dict(check=check, first_output=first, outputs_sha256=outputs.hexdigest(),
                  scan_sha256=checksum(scan), writes_sha256=checksum(updates), counts=dict(counts))
    return result, updates
