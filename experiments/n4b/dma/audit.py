"""Reconstruct accepted writes separately from completion and scan the full window."""
from hashlib import sha256

from ...n4a.layout import expected, initial
from ...r6c.bytespec import BASE


def check(rows, starts):
    memory = bytearray(initial())
    final = expected()
    report = {}
    for name, first, after in zip(starts, starts.values(), [*list(starts.values())[1:], len(rows)+1]):
        job = rows[first-1:after-1]
        base = job[0][0]["base"]
        address = None
        words = []
        written = transfers = stores = responses = 0
        for n, (pins, post, pre) in enumerate(job, first):
            if pins["rst"]:
                continue
            if pre["beat_valid"] and pre["beat_ready"]:
                transfers += 1
            stores += pre["store"]
            if pre["awvalid"] and pins["awready"]:
                address = pre["awaddr"] - BASE
            if pre["wvalid"] and pins["wready"]:
                words.append((pre["wdata"], pre["wstrb"]))
            if address is not None:
                for word, mask in words:
                    for i, byte in enumerate(word.to_bytes(4, "little")):
                        if not mask >> i & 1:
                            continue
                        want = base-BASE+(0x200+written if written < 700 else 0x500+written-700)
                        if written >= 875 or address+i != want or byte != final[want]:
                            raise ValueError(f"{name} sample {n}: unexpected byte at {BASE+address+i:#x}")
                        memory[address+i] = byte
                        written += 1
                    address += 4
                words.clear()
            response = pre["bready"] and pins["bvalid"]
            if response:
                responses += 1
                address = None
            if post["done"] and not pre["done"]:
                if not response or pins["bresp"] or responses != 55 or written != 875:
                    raise ValueError(f"{name} sample {n}: early completion")
        if name.startswith("illegal_"):
            if written or transfers or stores or responses:
                raise ValueError(f"{name}: observed side effects")
            continue
        report[name] = dict(transfers=transfers, stores=stores, responses=responses,
                            written=written, memory_sha256=sha256(memory).hexdigest())
    # Unlike firmware, this standalone master does not write an exit code.
    if memory != initial()[:4]+final[4:]:
        raise ValueError("output, padding or guard bytes differ")
    return report
