"""Decode each destination from its last boundary. Match patterns on accepted history."""
from random import Random

from ..stage39c import Design, require


def design(kind, w):
    if kind == "a":
        return Design("Decode", "", dict(rst=1, src_valid=1, src_data=4*w, src_heads=4,
                                         src_seed=w, dst_ready=1),
                      dict(src_ready=1, dst_valid=1, dst_data=4*w), "src_data", "dst_data")
    return Design("Detect", "", dict(rst=1, valid=1, symbol=1, value=w), dict(report=w+1),
                  "value", "report")


def inputs(kind, w):
    idle = dict.fromkeys(design(kind, w).inputs, 0)
    yield idle | dict(rst=1)
    rng = Random(52100+w)
    mask = 2**w-1
    if kind == "a":
        for index in range(256):
            bits = rng.getrandbits(4*w) if index else 1
            seed = rng.getrandbits(w) if index else mask
            row = idle | dict(src_valid=1, src_data=bits, src_seed=seed, src_heads=index % 16)
            if index % 4 == 1:
                yield row
                yield row
            if index == 67:
                yield idle | dict(rst=1)
            yield row | dict(dst_ready=1)
        yield idle | dict(dst_ready=1)
        yield idle | dict(dst_ready=1)
    else:
        for n in range(64):
            yield idle | dict(rst=1)
            for i in range(6):
                if i in (2, 4):
                    yield idle | dict(symbol=rng.randrange(2), value=rng.getrandbits(w))
                bits = mask if i in (2, 4) else rng.getrandbits(w)
                yield idle | dict(valid=1, symbol=(n >> i) % 2, value=bits)
        yield idle


def decode(p, w):
    result = 0
    for dest in range(4):
        word = 0
        for src in range(dest, -1, -1):
            word ^= p["src_data"]//(2**(w*src)) % 2**w
            if p["src_heads"] & (1 << src):
                break
        else:
            word ^= p["src_seed"]
        result += word << (w*dest)
    return result


def expected(kind, w, sequence, old=False):
    saved = None
    history = ""
    report = 0
    rows = []
    for p in sequence:
        if kind == "a":
            def pins():
                return dict(src_ready=int(saved is None or p["dst_ready"]),
                            dst_valid=int(saved is not None), dst_data=saved or 0)
            before = pins()
            if p["rst"]:
                saved = None
            else:
                if p["dst_ready"]:
                    saved = None
                if saved is None and p["src_valid"]:
                    saved = p["src_data"] if old else decode(p, w)
            after = pins()
        else:
            before = dict(report=report)
            report = 0
            if p["rst"]:
                history = ""
            elif p["valid"]:
                history += str(p["symbol"])
                hit = bool(p["symbol"]) if old else history.endswith("101")
                report = int(hit)*2**w + (p["value"] + int(hit and not old)) % 2**w
            after = dict(report=report)
        row = dict(inputs=p, expect=after)
        if rows:
            row["before"] = before
        rows.append(row)
    return rows


def vectors(kind, w):
    rows = expected(kind, w, list(inputs(kind, w)))
    if kind == "a":
        accepted = [r for r in rows[1:] if r["inputs"]["src_valid"] and r["before"]["src_ready"]]
        counts = dict(accepted=len(accepted), masks=len({r["inputs"]["src_heads"] for r in accepted}),
                      stalls=sum(not r["before"]["src_ready"] for r in rows[1:]),
                      cancelled=sum(r["inputs"]["rst"] and r["before"]["dst_valid"] for r in rows[1:]))
        require(counts == dict(accepted=256, masks=16, stalls=129, cancelled=1), counts)
    else:
        hits = [r for r in rows if r["expect"]["report"] >= 2**w]
        counts = dict(hits=len(hits), wrapped=sum(r["expect"]["report"] == 2**w for r in hits),
                      doubles=sum(len([r for r in rows[i:i+9] if r["expect"]["report"] >= 2**w]) > 1
                                  for i in range(1, len(rows)-1, 9)))
        require(counts["hits"] == 32 and counts["wrapped"] and counts["doubles"], counts)
    return rows, counts


def corrupt(kind, w, rows):
    edits = (dict(seed=lambda p: dict(src_seed=0), head=lambda p: dict(src_heads=p["src_heads"] & 7),
                  stall=lambda p: dict(dst_ready=1)) if kind == "a" else
             dict(bit=lambda p: dict(symbol=0), high=lambda p: dict(value=p["value"] % 2**(w-1)),
                  gap=lambda p: dict(valid=1)))
    for name, edit in edits.items():
        bad = [r | dict(inputs=r["inputs"] | edit(r["inputs"])) for r in rows]
        actual = expected(kind, w, [r["inputs"] for r in bad])
        first = next((i, phase) for i, (r, a) in enumerate(zip(bad, actual, strict=True), 1)
                     for phase in ("before", "expect") if r.get(phase) != a.get(phase))
        yield name, bad, (first[0], "after" if first[1] == "expect" else "before")
