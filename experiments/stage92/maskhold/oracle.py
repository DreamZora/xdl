"""Independent per-bit dictionary and transaction model. No compiler calls or generated RTL."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
from random import Random

HERE = Path(__file__).resolve().parent
W = 73
ALL = (1 << W) - 1
HIGH = 1 << (W - 1)
SEED = 0x6D61736B
INPUTS = dict(rst=1, offer=1, addr=2, payload=W, patch_bits=W, take=1, lookup=2)
OUTPUTS = dict(ready=1, write_en=4, response=1, record_addr=2, record_word=W, did_change=1,
               decoded=W, revision=8)
BASE = "PatchDirectory.xdl"
SUBSTITUTE = ("let result = old ^ ((old ^ payload) & select_bits)\n        let different = result != old",
              "inst edit = XMaskMerge[W = W](prior = old, replacement = payload, mask = select_bits)\n"
              "        let result = edit.merged\n        let different = edit.changed")
MUTANTS = {
    "outside": ("let modify = fire & different", "let modify = fire & (payload != old)"),
    "identical": ("let modify = fire & different", "let modify = fire & (select_bits != 0)"),
    "upper": ("let select_bits = patch_bits", f"let select_bits = patch_bits & {HIGH-1}"),
    "blocked": ("let modify = fire & different", "let modify = offer & different"),
    "wrong_entry": ("let old = addr == 0", "let old = lookup == 0"),
    "stale_reply": ("next word = fire ? result", "next word = fire ? old"),
}


def replace(text, pair):
    src, dest = pair
    if text.count(src) != 1:
        raise ValueError(src)
    return text.replace(src, dest)


def encode(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"))


def sha(data):
    return sha256(data).hexdigest()


def patch(word, supplied, selected):
    # Choose each bit separately from the source strings. Never derive the oracle from RTL.
    a, b, flags = (format(n, f"0{W}b") for n in (word, supplied, selected))
    bits = [x if choose == "0" else y for x, y, choose in zip(a, b, flags, strict=True)]
    return int("".join(bits), 2)


def vectors():
    bank = [0] * 4
    pending = tag = dirty = data = count = 0
    stats, rows = Counter(), []
    rng = Random(SEED)
    held = None

    def beat(addr=0, payload=0, patch_bits=0, *, offer=1, take=1, lookup=0, rst=0):
        nonlocal pending, tag, dirty, data, count, held
        inp = dict(rst=rst, offer=offer, addr=addr, payload=payload, patch_bits=patch_bits,
                   take=take, lookup=lookup)
        if rst and (offer or take) or held is not None and not rst and held != (addr,payload,patch_bits,offer):
            raise ValueError("illegal handshake")

        def sample():
            ready = int(not pending or take)
            changed = int(patch(bank[addr], payload, patch_bits) != bank[addr])
            enables = (1 << addr) if ready and offer and changed else 0
            return dict(ready=ready, write_en=enables, response=pending, record_addr=tag,
                        record_word=data, did_change=dirty, decoded=bank[lookup], revision=count)

        pre = sample()
        held = None
        if rst:
            stats["resets"] += 1
            stats["cancelled"] += pending
            bank[:] = [0] * 4
            pending = tag = dirty = data = count = 0
        else:
            if pending and take:
                stats["delivered"] += 1
                pending = 0
            elif pending:
                stats["backpressure"] += 1
            if offer and not pending:
                stats["accepted"] += 1
                tag = addr
                pending = 1
                data = patch(bank[addr], payload, patch_bits)
                dirty = int(bank[addr] != data)
                if dirty:
                    stats["writes"] += 1
                    stats["write_entry_"+str(addr)] += 1
                    stats["same_cycle_lookup"] += int(lookup == addr)
                    stats["wraps"] += int(count == 255)
                    bank[addr] = data
                    count = (count + 1) % 256
                else:
                    stats["skip_empty" if patch_bits == 0 else
                          "skip_equal" if bank[addr] == payload else "skip_unselected"] += 1
            elif offer:
                held = addr, payload, patch_bits, offer
                stats["blocked"] += 1
        rows.append(dict(inputs=inp, expect=sample(), **(dict(before=pre) if rows else {})))

    def reset():
        beat(rst=1, offer=0, take=0)

    reset()
    beat(2, HIGH, 0)
    beat(2, HIGH, 1)
    beat(2, HIGH, HIGH, lookup=2)
    for take in (0, 0, 1):
        beat(2, 1, 1, take=take, lookup=2)
    beat(2, 1, 1, lookup=0)
    beat(0, ALL, ALL, take=0)
    reset()
    for addr in (2,0,3,1):
        for bit in range(W):
            flag = 1 << bit
            beat(addr, flag, flag, lookup=addr)
            beat(addr, flag, flag, lookup=addr)
            beat(addr, ALL, flag, lookup=addr ^ 1)
            beat(addr, 0, flag, lookup=addr)
    for n in range(1133):
        if n in (144, 550, 913):
            reset()
            continue
        if held is not None:
            addr, payload, selected, offer = held
        else:
            addr, payload, offer = rng.randrange(4), rng.getrandbits(W), rng.randrange(5) != 0
            selected = rng.choice([0, ALL, rng.getrandbits(W), 1 << rng.randrange(W)])
        beat(addr, payload, selected, offer=int(offer), lookup=rng.randrange(4), take=rng.randrange(2))
    if held is not None:
        beat(*held[:3])
    for i in range(4):
        beat(lookup=i, offer=0)
    if pending or held or stats["accepted"] != stats["delivered"] + stats["cancelled"]:
        raise ValueError("lost command")
    if not all(stats[k] for k in ("skip_equal","skip_unselected","skip_empty","wraps","blocked",
                                  "same_cycle_lookup","cancelled")):
        raise ValueError("incomplete stress")
    return rows, dict(stats)


def expected_faults(rows):
    """Each injected error has one observable discrepancy at its first distinguishing edge."""
    expected = {}
    bank = [0] * 4
    for i, row in enumerate(rows, 1):
        if "before" not in row:
            continue
        inp, pre = row["inputs"], row["before"]
        if inp["rst"]:
            bank = [0] * 4
            continue
        a, m, v = inp["addr"], inp["patch_bits"], inp["payload"]
        old = bank[a]
        accepted = pre["ready"] and inp["offer"]
        wrong = bank[0] if inp["lookup"] == 0 else bank[a if a else 3]
        conditions = {
            "outside": accepted and v != old,
            "identical": accepted and m != 0,
            "upper": accepted and patch(old, v, m % HIGH) != old,
            "blocked": inp["offer"] and patch(old, v, m) != old,
            "wrong_entry": accepted and patch(wrong, v, m) != wrong,
        }
        for name, enabled in conditions.items():
            got = 1 << a if enabled else 0
            if got != pre["write_en"]:
                expected.setdefault(name, [i,"before","write_en",pre["write_en"],got])
        if accepted:
            bank[a] = patch(old, v, m)
            if bank[a] != old:
                expected.setdefault("stale_reply", [i,"after","record_word",bank[a],old])
    if set(expected) != set(MUTANTS):
        raise ValueError("mutant coverage")
    return expected


def freeze():
    base = (HERE/BASE).read_text()
    candidate = replace(base, SUBSTITUTE)
    rows, stats = vectors()
    text = "".join(encode(row)+"\n" for row in rows)
    fields = dict(base=sha(base.encode()), candidate=sha(candidate.encode()),
                  model=sha(Path(__file__).read_bytes()), vectors=sha(text.encode()),
                  coverage=sha(encode(stats).encode()), first=sha(encode(expected_faults(rows)).encode()),
                  injections=sha(encode({k:sha(replace(candidate,v).encode())
                                         for k,v in MUTANTS.items()}).encode()))
    return fields, text


if __name__ == "__main__":
    print(json.dumps(freeze()[0], indent=2, sort_keys=True))
