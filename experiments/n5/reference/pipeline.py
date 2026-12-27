"""Correlate every active CMAC lane with its own CSC position and CACC row."""
from collections import deque
from operator import mul
from pathlib import Path
import struct

from . import PAD, accumulators, feature_offset, round_sum, weight_offset

WORD = struct.Struct("<8b")
MASKS = [int.from_bytes(bytes(255 if mask >> i & 1 else 0 for i in range(8)), "little")
         for mask in range(256)]


def signed(v, bits):
    return v - (1 << bits) if v & (1 << (bits-1)) else v


def schedule(features):
    """84 spatial positions in six stripes for the fixed upstream program."""
    start = 0
    for length in (16, 16, 16, 16, 8, 12):
        for channel in range(0, 55, 8):
            n = min(8, 55-channel)
            for ky in range(5):
                for kx in range(5):
                    for position in range(start, start+length):
                        oy, ox = divmod(position, 7)
                        y, x = 3*oy+ky-2, 4*ox+kx-2
                        if 0 <= y < 33 and 0 <= x < 24:
                            addr = feature_offset(y, x, channel)
                            data = features[addr:addr+n]
                        else:
                            data = bytes([PAD])*n
                        yield oy, ox, channel, ky, kx, int.from_bytes(data, "little")
        start += length


def stages(log: Path, features: bytes, weights: bytes):
    totals = {(y, x, k): v for y, x, k, v in accumulators(features, weights)}
    steps = list(schedule(features))
    w = {}
    for k in range(25):
        for c in range(0, 55, 8):
            for y in range(5):
                for x in range(5):
                    addr = weight_offset(k, y, x, c)
                    w[k, y, x, c] = int.from_bytes(weights[addr:addr+min(8, 55-c)], "little")
    lanes = [0]*8
    pending = [deque() for _ in lanes]
    outputs = [deque() for _ in lanes]
    running = {}
    first = None
    sums = bad_feedback = bad_final = final_count = 0
    with log.open("rb") as lines:
        for line in lines:
            if line.startswith(b"N5 dot "):
                fields = line.split()
                if fields[11] != b"1":
                    continue
                name = fields[3]
                lane = int(name[-1:]) + (4 if b"u_partition_mb." in name else 0)
                group, step = divmod(lanes[lane], len(steps))
                k = 8*group+lane
                y, x, c, ky, kx, want_data = steps[step]
                if k >= 25:
                    raise ValueError(f"extra CMAC event on lane {lane}")
                want_weight = w[k, ky, kx, c]
                data, weight, nz, wnz, valid, wvalid, product = (int(v, 16) for v in fields[4:11])
                # Inactive data bytes may hold old values. Only the selected
                # lanes are observed; the seventh channel tail has one spare.
                data &= MASKS[nz & valid]
                weight &= MASKS[wnz & wvalid]
                mask = (1 << (8*min(8, 55-c)))-1
                a = WORD.unpack(want_data.to_bytes(8, "little"))
                b = WORD.unpack(want_weight.to_bytes(8, "little"))
                dot = sum(map(mul, a, b))
                got = data & mask, weight, signed(product, 19)
                if got != (want_data, want_weight, dot):
                    raise ValueError(f"CMAC tick {int(fields[2])} lane {lane} y,x,k={y,x,k} "
                                     f"ky,kx,c={ky,kx,c} got {got}, expected {want_data,want_weight,dot}")
                key = y, x, k
                prior = running.get(key, 0)
                running[key] = prior+dot
                pending[lane].append((key, dot, prior, (c, ky, kx) != (0, 0, 0),
                                      (c, ky, kx) == (48, 4, 4)))
                lanes[lane] += 1
            elif line.startswith(b"N5 sum "):
                fields = line.split()
                lane = int(fields[3][-1:])
                tick = int(fields[2])
                if fields[7] == b"1":
                    if not pending[lane]:
                        raise ValueError(f"CACC tick {tick} lane {lane}: no CMAC producer")
                    key, dot, prior, partial, last = pending[lane].popleft()
                    data, operand, enabled, _, result, final = (int(v, 16) for v in fields[4:10])
                    actual = signed(operand, 34) if enabled else 0
                    if (signed(data, 22), enabled, final) != (dot, partial, last):
                        raise ValueError(f"CACC tick {tick} lane {lane}: wrong contribution or flags")
                    if signed(result, 35) != actual+dot:
                        raise ValueError(f"CACC tick {tick} lane {lane}: wrong adder output")
                    if actual != prior:
                        bad_feedback += 1
                        if not first:
                            first = dict(tick=tick, lane=lane, signal="in_op", y=key[0], x=key[1],
                                         k=key[2], actual=actual, expected=prior)
                    if last:
                        outputs[lane].append(key)
                    sums += 1
                if fields[12] == b"1":
                    if not outputs[lane]:
                        raise ValueError(f"CACC tick {tick} lane {lane}: extra final result")
                    key = outputs[lane].popleft()
                    actual = signed(int(fields[13], 16), 32)
                    expected = round_sum(totals[key])
                    if actual != expected:
                        bad_final += 1
                        if not first:
                            first = dict(tick=tick, lane=lane, signal="out_final_data", y=key[0],
                                         x=key[1], k=key[2], actual=actual, expected=expected)
                    final_count += 1
    if (lanes != [58800] + [44100]*7 or sums != 367500 or final_count != 2100
            or any(pending) or any(outputs) or running != totals):
        raise ValueError(f"incomplete or inconsistent intermediate trace: {lanes}, {sums}, {final_count}")
    return dict(dots=sum(lanes), sums=sums, first_cacc=first, feedback_mismatches=bad_feedback,
                final_count=final_count, final_mismatches=bad_final)
