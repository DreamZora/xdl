"""Check actual masked writes separately from read_old and read_new visibility."""
from hashlib import sha256

from xumi_tools.coverage import require
from xumi_tools.replay.writes import compare_masked_writes
from . import operation


def unpack(c, event, enables, data):
    """Only actual E and D produce physical fragments. Bit zero is the first word LSB."""
    limit = c.width*c.depth
    require(len(enables)*4 == limit and len(data)*4 == limit, f"incomplete probes at {event}")
    require(all(ch in "0123456789abcdef" for ch in enables+data), f"unknown probes at {event}")
    e, d = int(enables, 16), int(data, 16)
    writes = []
    for address in range(c.depth):
        shift = address*c.width
        valid = (e >> shift) & c.full
        if valid:
            writes.append([event, address, (d >> shift) & c.full, valid])
    return writes


def compare(c, total, accepted, observed, samples):
    return compare_masked_writes(range(1, total+1), accepted, observed, latency=0,
                                 depth=c.depth, width=c.width, sampled_edges=samples)


def merge(old, data, mask):
    return (old & ~mask) | (data & mask)


def audit(c, rows, commands, name, changes, text):
    accepted = {t: [a, d, m] for t, a, d, m in commands}
    physical = [0]*c.depth  # Pinned digital model initializes the SB_DFFEs.
    logical = [0]*c.depth
    known = [0]*c.depth
    samples, writes, wrong_state, incorrect = [], [], [], []
    held = reset = unknown = same_word = 0
    bypass = (c.mode == "read_new") != (name == "policy")
    q = 0
    read_known = c.full
    scan = []
    history = sha256()
    for event, (row, line) in enumerate(zip(rows, text.splitlines(), strict=True), 1):
        pins = row["inputs"]
        idx, drive, enable, data, state, after = line.split()
        stimulus = "".join(f"{pins[key]:0{w}b}" for key, w in c.ports[0].items())
        require(drive == stimulus and int(idx) == event, f"wrong input at {event}")
        samples.append(int(idx))
        observed = unpack(c, event, enable, data)
        planned = changes.get(event, accepted.get(event))
        require(observed == ([[event, *planned]] if planned and planned[2] else []),
                f"wrong pin injection at {event}: {observed}")
        writes.extend(observed)

        read, addr, _, _, _ = operation(c, row)
        expected = accepted.get(event)
        if pins["rst"]:
            q = 0
            read_known = c.full
            reset += 1
        elif read:
            q = physical[addr] if addr < c.depth else 0
            read_known = known[addr] if addr < c.depth else c.full
            if c.mode == "read_new" and expected and addr == expected[0]:
                read_known |= expected[2]
            # Injection is on storage DFFE pins, downstream of any read bypass.
            if bypass and expected and addr == expected[0]:
                q = merge(q, expected[1], expected[2])
        else:
            held += 1
        if expected:
            a, value, mask = expected
            logical[a] = merge(logical[a], value, mask)
            known[a] |= mask
        for _, a, d, mask in observed:
            new = merge(physical[a], d, mask)
            same_word += int(new == physical[a])
            physical[a] = new
        actual = sum(v << (i*c.width) for i, v in enumerate(physical))
        require(len(state)*4 == c.width*c.depth and int(state, 16) == actual, f"Q mismatch at {event}")
        if physical != logical:
            wrong_state.append(event)
        history.update(b"".join(k.to_bytes(2, "big") for k in known))

        result = row["after"]
        require(after == f"{result['hit']['value']}{q:0{c.width}b}", f"wrong read path at {event}")
        original = result[c.pin]
        require(original["known"] == read_known, f"wrong unwritten-bit mask at {event}")
        diff = (q ^ original["value"]) & original["known"]
        unknown += c.width-original["known"].bit_count()
        if diff:
            incorrect.append(dict(event=event, expected=original, actual=q, wrong_bits=diff))
        if event > len(rows)-8 and addr < c.depth:
            require(read and not pins["rst"] and addr == len(scan) and q == physical[addr], "wrong sweep")
            scan.append(q)
    require(known == [c.full]*c.depth and len(scan) == c.depth, "incomplete final sweep")
    check = compare(c, len(rows), commands, writes, samples)
    require(check["differences"] == len(changes)
            and check["status"] == ("failed" if changes else "matched")
            and (not changes or check["first"]["event"] == min(changes)), f"escaped fault {name}")
    if name == "normal":
        require(not incorrect and not wrong_state, "wrong unmodified implementation")
        try:
            compare(c, len(rows), commands, writes, samples[:-1])
        except ValueError as error:
            require("observation calendar" in str(error) and str(len(rows)) in str(error), error)
            truncation = str(error)
        else:
            raise ValueError("truncated calendar accepted")
    else:
        truncation = None
    if name == "repeat":
        require(not incorrect and not wrong_state, "same-value replay should only affect writes")
    if name == "policy":
        require(incorrect and incorrect[0]["event"] == (11 if c.mode == "read_old" else 3)
                and not wrong_state, "policy escaped")
    return dict(check=check, first_error=incorrect[0] if incorrect else None, changed_outputs=len(incorrect),
                first_state=wrong_state[0] if wrong_state else None, changed_states=len(wrong_state),
                held=held, resets=reset, unknown_bits=unknown, known_sha256=history.hexdigest(),
                same_value_writes=same_word, truncation=truncation, sweep=scan,
                trace=sha256(text.encode()).hexdigest()), writes
