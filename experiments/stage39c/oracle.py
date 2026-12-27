"""Independent transactions and pre/post observations for both projects."""
from collections import Counter
from random import Random

from . import QUERY, VOICE, require


def image(design):
    if design == QUERY:
        return [(0x1529 + 119*i) % 65536 for i in range(256)]
    require(design == VOICE, "unknown design")
    return [2*min(i, 255-i) for i in range(256)]


def queries():
    def row(key=0, slot=0, lanes=0, reading=0, *, rst=0, query=1, take=1, update=0):
        return dict(rst=rst, update=update, slot=slot, lanes=lanes, reading=reading,
                    query=query, key=key, take=take)

    yield row(7, 7, 3, 1, rst=1, update=1)
    for i in range(256):
        yield row(i)
    # Snapshot low byte, hold it over live writes, then deliver and replace together.
    yield row(7, 7, 1, 0x55ee, update=1)
    yield row(7, 7, 2, 0xaacc, take=0, update=1)
    yield row(7, 7, 3, 0x1234, take=0, update=1)
    yield row(7)
    yield row(7, 7, 3, 0xabcd, rst=1, update=1)
    yield row(7)
    for lane in range(4):
        for i in range(256):
            yield row(i, i, lane, (347*i + 19753*lane) % 65536, update=1)
    rng = Random(391)
    for i in range(512):
        # Repeat exactly the same request during stalls. Sampling is independent.
        query, key = rng.getrandbits(1), rng.randrange(256)
        for _ in range(i % 3):
            yield row(key, key, rng.randrange(4), rng.randrange(65536), update=1, query=query, take=0)
        yield row(key, rng.randrange(256), rng.randrange(4), rng.randrange(65536),
                  update=1, query=query, take=1)
    for i in reversed(range(256)):
        yield row(i)
    yield row(query=0)


def query_outputs(inputs, old, counts):
    words = image(QUERY)
    pending, tag, reply, checksum = 0, 0, 0, 0
    for p in inputs:
        if p["rst"]:
            counts["cancelled"] += pending
            counts["reset_write"] += p["update"]
            pending = tag = reply = checksum = 0
        else:
            do_read = p["query"] and (not pending or p["take"])
            if pending and p["take"]:
                counts["delivered"] += 1
                counts["replaced"] += int(do_read)
                checksum = ((checksum*2) % 65536 + checksum//32768) ^ (257*tag) ^ reply
                pending = 0
            elif pending:
                counts["stalled"] += 1
                counts["held_live_update"] += int(p["update"] and p["slot"] == tag and p["lanes"] != 0)
            prior = words[p["key"]]
            if p["update"]:
                for lane in (0, 1):
                    if p["lanes"] & (1 << lane):
                        shift = 8*lane
                        replace = (words[p["slot"]] ^ p["reading"]) & (255 << shift)
                        words[p["slot"]] ^= replace
                if do_read:
                    if p["slot"] == p["key"]:
                        counts[f"same_lanes_{p['lanes']}"] += 1
                    else:
                        counts["different"] += 1
            if do_read:
                counts["accepted"] += 1
                tag, pending = p["key"], 1
                reply = prior if old else words[tag]
        yield dict(ready=int(not pending or p["take"]), valid=pending,
                   tag=tag, reply=reply, checksum=checksum)


def tones():
    def row(*, advance=16, offset=0, attenuate=0, rst=0, tick=1, patch=0, point=0, level=0):
        return dict(rst=rst, tick=tick, increment=advance, offset=offset, attenuate=attenuate,
                    patch=patch, point=point, level=level)

    yield row(rst=1, patch=1, point=0, level=1)
    for _ in range(256):
        yield row()
    yield row(offset=11, patch=1, point=11, level=201, attenuate=1)
    yield row(tick=0, patch=1, point=11, level=63)
    yield row(offset=10)
    yield row(rst=1, patch=1, point=11, level=0)
    yield row(offset=11)
    for i in range(256):
        yield row(point=(i+1) % 256, patch=1, level=255-i, attenuate=i%2)
    rng = Random(392)
    for _ in range(1024):
        yield row(advance=rng.randrange(4096), offset=rng.randrange(256),
                  attenuate=rng.getrandbits(1), tick=rng.getrandbits(1), patch=1,
                  point=rng.randrange(256), level=rng.randrange(256))
    yield row(rst=1)
    for _ in range(256):
        yield row()
    yield row(tick=0)
    yield row(tick=0)


def voice_outputs(inputs, old, counts):
    table = image(VOICE)
    phase, queued, dac = 0, None, 128
    for p in inputs:
        strobe = 0
        if p["rst"]:
            counts["cancelled"] += int(queued is not None)
            counts["reset_write"] += p["patch"]
            phase, queued, dac = 0, None, 128
        else:
            if queued is not None:
                counts["delivered"] += 1
                dac, queued, strobe = queued, None, 1
            index = (phase//16 + p["offset"]) % 256
            prior = table[index]
            if p["patch"]:
                table[p["point"]] = p["level"]
                if p["tick"]:
                    counts["same" if p["point"] == index else "different"] += 1
                else:
                    counts["paused_update"] += 1
            if p["tick"]:
                counts["accepted"] += 1
                counts["attenuated"] += p["attenuate"]
                x = prior if old else table[index]
                queued = (x+128)//2 if p["attenuate"] else x
                counts["wrap"] += int(phase+p["increment"] >= 4096)
                phase = (phase+p["increment"]) % 4096
        yield dict(strobe=strobe, dac=dac)


def trace(design, old=False):
    inputs = list(queries() if design == QUERY else tones())
    model = query_outputs if design == QUERY else voice_outputs
    counts = Counter()
    rows, last = [], None
    for pins, result in zip(inputs, model(inputs, old, counts), strict=True):
        row = dict(inputs=pins, expect=result)
        if last is not None:
            before = last.copy()
            if design == QUERY:
                before["ready"] = int(not last["valid"] or pins["take"])
            row["before"] = before
        rows.append(row)
        last = result
    require(counts["accepted"] == counts["delivered"] + counts["cancelled"], "unaccounted responses")
    return rows, dict(counts)


def sensitivity(design, old):
    """Write zero then collide with a single changed data bit, observing the consuming FF."""
    idle = dict.fromkeys(design.inputs, 0)
    if design == QUERY:
        clear = idle | dict(update=1, lanes=3)
        read = clear | dict(query=1)
        deliver = idle | dict(take=1)
        model = query_outputs
    else:
        clear = idle | dict(patch=1)
        read = clear | dict(tick=1)
        deliver = idle
        model = voice_outputs
    inputs = []
    for i in range(design.inputs[design.data]):
        for x in (0, 1 << i):
            inputs.extend([idle | dict(rst=1), clear, read | {design.data: x}, deliver])
    outputs = list(model(inputs, old, Counter()))
    rows = []
    for i, (pins, result) in enumerate(zip(inputs, outputs, strict=True)):
        row = dict(inputs=pins, expect=result)
        if i:
            row["before"] = outputs[i-1]
            if design == QUERY and pins["take"]:
                row["before"] = row["before"] | {"ready": 1}
        rows.append(row)
    for i in range(design.inputs[design.data]):
        a, b = (outputs[8*i+n][design.sink] for n in (3, 7))
        require(a == 0 and b == (0 if old else 1 << i), "insensitive data lane")
    return rows
