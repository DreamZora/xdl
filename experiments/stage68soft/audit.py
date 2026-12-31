"""Separate accepted commands, physical writes, retained words and external visibility."""
from hashlib import sha256
from xumi_tools.coverage import require
from ..stage64ram import DEPTH, INPUTS, OUTPUTS
from ..stage66replay import split, word


def read_edge(log, event, sample):
    marker, enable, common, last, bits = next(log).split()
    require(marker == "q" and [len(v) for v in (enable, common, last, bits)] == [64, 4, 4, 1024],
            f"truncated pins at {event}")
    active = int(enable, 16)
    require(active.bit_count() <= 1, f"multiple enabled words at {event}")
    require(int(common, 16) == sample, f"shared D mismatch at {event}")
    address = active.bit_length() - 1
    command = [address, int(last if address == 255 else common, 16)] if active else None
    return command, int(bits, 16)


def apply(state, command):
    address, data = command
    offset = 16*address
    return state & ~(65535 << offset) | (data << offset)


def expected_commands(name, accepted, rows):
    planned = {event: [address, data] for event, address, data in accepted}
    require(planned[390] == [255, 23163] and 398 not in planned and 338 not in planned,
            "changed reset crossing")
    if name == "drop":
        del planned[390]
    if name == "repeat":
        planned[398] = planned[390]
    if name == "reset":
        planned[338] = [rows[336]["expect"]["cursor"], rows[337]["inputs"]["sample"]]
    return planned


def trace(name, log, rows, accepted):
    expected = expected_commands(name, accepted, rows)
    reference = {event: [a, d] for event, a, d in accepted}
    writes, changed, public, storage = [], [], [], []
    physical = logical = 0  # Only the fixed gate model initializes every DFFE to zero.
    before = last = observed = None
    pins_hash = sha256()
    scan, transfers = [], []
    edges = collisions = known = cold = reads = holds = resets = 0
    for event, row in enumerate(rows, 1):
        pins = row["inputs"]
        step, actual, after = next(log).split()
        require(int(step) == event and actual == word(pins), f"changed stimulus at {event}")
        ports = split(after, OUTPUTS)
        pins_hash.update((after+"\n").encode())
        if pins["rx_clk"] and not before["rx_clk"]:
            require(all(pins[k] == before[k] for k in INPUTS if not k.endswith("_clk")),
                    f"unstable input at {event}")
            edges += 1
            if not pins["rx_rst"] and pins["take"] and last["pending"] == "1":
                transfers.append([event, int(last["cursor"], 2), pins["sample"]])
            cmd, state = read_edge(log, event, pins["sample"])
            require(cmd == expected.get(event), f"wrong physical write {event}: {cmd}")
            if cmd != reference.get(event):
                changed.append(event)
            if pins["rx_rst"]:
                observed = 0
                resets += 1
            elif pins["read_en"]:
                address = pins["address"]
                observed = (physical >> (16*address)) & 65535
                reads += 1
                collisions += int(bool(cmd and cmd[0] == address))
                if event > len(rows)-4*DEPTH:
                    require(address == len(scan) and row["expect"]["observed"] == observed, "wrong sweep")
                    scan.append(int(ports["observed"], 2))
            else:
                holds += 1
            if cmd:
                writes.append([event, *cmd])
                physical = apply(physical, cmd)
            require(state == physical, f"write did not reach Q at event {event}")
            if event in reference:
                logical = apply(logical, reference[event])
            if logical != state:
                storage.append(event)

        for key, width in OUTPUTS.items():
            value = row["expect"][key]
            if value is None:
                require(event <= 5 and set(ports[key]) <= set("01"), "unexpected cold state")
                cold += width
                continue
            known += width
            target = observed if key == "observed" else value
            require(ports[key] == f"{target:0{width}b}", f"incorrect output {key} at {event}")
            if value != target:
                public.append(event)
        before, last = pins, ports
    require(transfers == accepted and len(accepted) == 405, "changed physical transaction acceptance")
    require(next(log, None) is None and (edges, len(set(scan)), reads, holds, resets) == (3088, 256, 2577, 498, 13),
            "incomplete event coverage")
    require(known == 722286 and cold == 146 and collisions == 149-(name == "drop"), "changed coverage")
    require(changed == dict(normal=[], drop=[390], repeat=[398], reset=[338])[name], "wrong mutation")
    require((bool(public), bool(storage)) == (name in ("drop", "reset"),)*2, "unexpected visibility")
    return dict(writes=writes, changed_commands=changed, first_output=public[0] if public else None,
                first_storage=storage[0] if storage else None, changed_outputs=len(public),
                changed_states=len(storage), known_bits=known, cold_bits=cold, edges=edges, reads=reads,
                holds=holds, collisions=collisions, sweep=len(scan), resets=resets,
                outputs_sha256=pins_hash.hexdigest(),
                sweep_sha256=sha256(b"".join(v.to_bytes(2, "big") for v in scan)).hexdigest())
