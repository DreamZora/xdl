"""Observe actual commands and the clocked array in the unpacked HX1K model."""
from hashlib import sha256
import json
from pathlib import Path

from xumi_tools.coverage import require
from ..stage66replay import OUTPUTS, PORTS, WARMUP, bits, packed, split, word

HERE = Path(__file__).resolve().parent
CASES = ("normal", "drop", "repeat", "reset")
CAPTURE = dict(WE=1, WCLKE=1, MASK=16, WADDR=11, WDATA=16)


def reference(rows):
    """Schedule transactions by receive-clock rank, without using device traces."""
    edges = [i for i, (before, after) in enumerate(zip(rows, rows[1:]), 2)
             if not before["inputs"]["rx_clk"] and after["inputs"]["rx_clk"]]
    commands = {name: {} for name in CASES}
    accepted = []
    for index, event in enumerate(edges):
        pins = rows[event-1]["inputs"]
        prior = rows[event-2]["expect"]
        if not pins["take"] or not prior["pending"]:
            continue
        payload = [prior["cursor"], pins["sample"]]
        commit = edges[index+1]
        if pins["rx_rst"]:
            commands["reset"][commit] = payload
            continue
        accepted.append([event, *payload])
        for name in CASES:
            if name == "drop" and rows[commit-1]["inputs"]["rx_rst"]:
                continue
            require(commit not in commands[name], "overlapping fault and real write")
            commands[name][commit] = payload
        commands["repeat"][edges[index+2]] = payload
    require(len(edges) == 3088 and len(accepted) == 405, "unexpected delivery count")
    require([len(commands[k]) for k in CASES] == [405, 404, 810, 406], "inactive mutation")
    return accepted, commands


def decode(write):
    """The bench latches these five signals directly at the RAM write edge."""
    require(write["WE"] == "1" and write["WCLKE"] in ("0", "1"), "unknown write control")
    if write["WCLKE"] == "0":
        return None
    require(write["MASK"] == "0"*16, "partial write")
    address = int(write["WADDR"], 2)
    require(address < 256, "unconnected high address bits changed")
    return [address, packed(int(write["WDATA"], 2))]


def audit(rows, trace, commands, name, expected_accepts):
    storage = [0]*256  # 66 verified all INIT bits in this particular image.
    writes, errors, changes, scan = [], [], [], []
    prev = raw = visible = last = None
    accepted = []
    read_count = collisions = unknown = checked = 0
    pins_hash = sha256()
    for step, (row, line) in enumerate(zip(rows, trace.splitlines(), strict=True), 1):
        index, drive, response, port_bits, sampled, stored = line.split()
        pins = row["inputs"]
        require(index == str(step) and drive == word(pins), f"stimulus {step}")
        block = split(port_bits, PORTS)
        actual = split(response, OUTPUTS)
        pins_hash.update((response+"\n").encode())
        clock, address = pins["rx_clk"], pins["address"]
        require(block["RCLK"] == block["WCLK"] == str(clock)
                and block["RE"] == "1" and block["RCLKE"] == str(pins["read_en"])
                and block["RADDR"] == bits(address, 11), f"RAM clock or read port {step}")
        if clock and prev["WCLK"] == "0":
            if not pins["rx_rst"] and pins["take"] and last["pending"] == "1":
                accepted.append([step, int(last["cursor"], 2), pins["sample"]])
            capture = split(sampled, CAPTURE)
            require(all(capture[k] == prev[k] for k in CAPTURE), f"unstable RAM write at {step}")
            command = decode(capture)
            clean = commands["normal"].get(step)
            if command != clean:
                changes.append(dict(event=step, expected=clean, actual=command))
            require(command == commands[name].get(step), f"unexpected landing at {step}")
            # Xumi observes the architectural write stage through a separate bypass.
            # None of the three physical faults is wired to that bypass.
            if pins["read_en"]:
                raw = storage[address]
                read_count += 1
                collisions += int(command is not None and command[0] == address)
                visible = clean[1] if clean and clean[0] == address else raw
            if pins["rx_rst"]:
                visible = 0
            if command:
                addr, data = command
                require(stored == bits(packed(data), 16), f"physical array mismatch at {step}")
                storage[addr] = data
                writes.append([step, addr, data])
            if step > len(rows)-4*256:
                require(pins["read_en"] and not pins["rx_rst"] and address == len(scan), "bad sweep")
                scan.append(int(actual["observed"], 2))
        require(block["RDATA"] == bits(None if raw is None else packed(raw), 16), f"RAM read {step}")
        prev, last = block, actual
        for port, width in OUTPUTS.items():
            value = row["expect"][port]
            if value is None:
                require(step <= WARMUP, f"late unknown at {step}")
                unknown += width
                continue
            checked += width
            if actual[port] != bits(value, width):
                require(port == "observed", f"other signal changed at {step}")
                errors.append(dict(event=step, expected=value, actual=int(actual[port], 2)))
        if visible is not None:
            require(actual["observed"] == bits(visible, 16), f"fault model mismatch at {step}")
    require(scan == storage and len(scan) == len(set(scan)) == 256, "incomplete physical sweep")
    require(len(writes) == len(commands[name]), "missed landing")
    require(accepted == expected_accepts, "changed transaction acceptance")
    require(bool(changes) == (name != "normal"), "fault escaped command audit")
    return dict(writes=writes, first_output=errors[0]["event"] if errors else None,
                first_error=errors[0] if errors else None, changed_outputs=len(errors),
                first_write=changes[0] if changes else None, changed_writes=len(changes),
                read_count=read_count, collisions=collisions, checked=checked, unknown=unknown,
                sweep_sha256=sha256(b"".join(v.to_bytes(2, "big") for v in scan)).hexdigest(),
                outputs_sha256=pins_hash.hexdigest(), trace_sha256=sha256(trace.encode()).hexdigest())


def canonical(value):
    return (json.dumps(value, sort_keys=True, separators=(",", ":"))+"\n").encode()


def ledger(rows):
    accepted, commands = reference(rows)
    return dict(input_sha256=sha256(b"".join(canonical(row["inputs"]) for row in rows)).hexdigest(),
                accepted=accepted, runs={}), commands
