"""Recover concrete input, bank and output transactions from observed pins."""
from collections import Counter
from hashlib import sha256
import json

from .feed import beats


def digest(data):
    encoded = json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    return sha256(encoded).hexdigest()


def transfers(case, rows, cancelled):
    """Check accepted transfers independently of how long the clock runs."""
    requests = iter(beats(case))
    # Padding around the 175 legal words belongs to the external checker.
    guard = (0xdeadbeef, 0xa5)
    memory = [guard] * 4 + [None] * 175 + [guard] * 4
    stats = Counter()
    issued, writes = [], []
    held = offered = None
    pending = None
    full_tiles = set()
    finished = False
    for tick, row in enumerate(rows, 1):
        p, v, after = (row[key] for key in ("inputs", "before", "after"))
        if p["rst"] != int(tick == 1):
            raise ValueError(f"unexpected reset at {tick}")
        if p["rst"]:
            if any(after[k] for k in ("used", "tag", "valid_out", "finished", "commit")):
                raise ValueError("reset failed to cancel pending work")
            continue
        if offered and (p["valid_in"], p["a_in"], p["b_in"]) != offered:
            raise ValueError(f"producer moved under stall at {tick}")
        offered = None
        if p["valid_in"] and not v["ready_in"]:
            offered = (1, p["a_in"], p["b_in"])
            if stats["accepted"] < 486:
                stats["input_wait"] += 1
        put = p["valid_in"] and v["ready_in"]
        if bool(v["wr_mask"]) != bool(put):
            raise ValueError(f"inconsistent write at {tick}")
        if len(full_tiles) != v["used"]:
            raise ValueError(f"incorrect bank occupancy at {tick}")
        if v["launch"]:
            number = len(issued)
            slot = number % 2
            if pending is not None or v["tag"] != number or slot not in full_tiles:
                raise ValueError(f"unavailable tile {number} at {tick}")
            if v["rd_slot"] != slot or v["rd_mask"] != (7 if number % 7 == 6 else 15):
                raise ValueError(f"wrong bank read at {tick}")
            pending = tick
            issued.append(tick)
            full_tiles.remove(slot)
            if put and slot == v["wr_slot"]:
                stats["same_slot"] += 1
        elif v["rd_mask"]:
            raise ValueError(f"extra bank consumption at {tick}")
        if put:
            b = next(requests, None)
            if b is None or (b.a, b.b) != (p["a_in"], p["b_in"]):
                raise ValueError(f"unexpected operand transfer at {tick}")
            number = 7 * (2*b.mb + b.nb) + b.k//4
            slot = number % 2
            if (slot in full_tiles or v["wr_slot"] != slot or
                    v["wr_mask"] != 1 << (b.k % 4)):
                raise ValueError(f"unavailable or misdirected bank write at {tick}")
            if b.k % 4 == 3 or b.k == 26:
                full_tiles.add(slot)
            stats["accepted"] += 1
            if pending is not None and tick > pending:
                stats["load_compute"] += 1
        if v["raw_done"] != (pending is not None and tick == pending + 15):
            raise ValueError(f"wrong done pulse before edge {tick}")
        if v["commit"] != (pending is not None and tick == pending + 16):
            raise ValueError(f"early or missing accumulation at {tick}")
        if v["publish"] != (v["commit"] and len(issued) % 7 == 0):
            raise ValueError(f"published an incomplete sum at {tick}")
        if v["publish"] and v["valid_out"]:
            raise ValueError(f"overwrote an undelivered result at {tick}")
        if v["commit"]:
            stats["commits"] += 1
            pending = None

        word = (v["out_addr"], v["out_sum"], v["out_value"], v["last"])
        if held is not None and (not v["valid_out"] or held != word):
            raise ValueError(f"writeback moved under stall at {tick}")
        held = None
        if v["valid_out"] and not p["ready_out"]:
            stats["output_wait"] += 1
            stats["last_wait"] += v["last"]
            held = word
        if v["valid_out"] and p["ready_out"]:
            addr, total, byte, last = word
            if not 0 <= addr < 175 or memory[addr+4] is not None:
                raise ValueError(f"duplicate or out-of-bounds write at {tick}: {addr}")
            if (total, byte) != (case.sums[addr] & 0xffffffff, case.quantized[addr] & 255):
                raise ValueError(f"incorrect spatial output at {addr}")
            memory[addr+4] = total, byte
            writes.append(word)
            if last != (len(writes) == 175):
                raise ValueError(f"wrong last flag at {tick}")
            finished = bool(last)
            if pending is not None and tick > pending:
                stats["compute_writeback"] += 1
                if put:
                    stats["triple_overlap"] += 1
        if bool(after["finished"]) != finished:
            raise ValueError(f"finished must follow last accepted word at {tick}")

    if cancelled:
        if finished or (cancelled == "computing" and pending is None) or (
                cancelled == "blocked" and held is None):
            raise ValueError("expected interrupted computation or writeback")
    else:
        if (not finished or None in memory or full_tiles or pending is not None
                or len(issued) != 126 or stats["commits"] != 126 or len(writes) != 175
                or stats["accepted"] != 486 or next(requests, None) is not None):
            raise ValueError("incomplete layer")
        if (memory[:4] + memory[-4:]) != [guard] * 8:
            raise ValueError("output guard overwritten")
        if not all(stats[k] for k in ("same_slot", "triple_overlap")):
            raise ValueError("absent bank collision or transfer overlap")
    return dict(name=case.name, cancelled=cancelled, samples=len(rows), launches=len(issued),
                writes=len(writes), counts=dict(stats), write_sha256=digest(writes),
                guarded_sha256=digest(memory), launch_sha256=digest(issued))
