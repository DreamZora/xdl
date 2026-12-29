"""Reference state advances once per completed access, never on a stalled request."""
from collections import Counter

from .vectors import ADDR


def clear_or_write(previous, operand, byte_enables, clear):
    """Translate little-endian write enables by updating individual byte lanes."""
    out = bytearray(previous.to_bytes(4, "little"))
    for lane, value in enumerate(operand.to_bytes(4, "little")):
        if byte_enables & 2**lane:
            out[lane] = out[lane] & ~value if clear else value
    return int.from_bytes(out, "little")


class Ledger:
    def __init__(self, edit=False):
        self.addr = dict(gain=44, limit=48, front=40) if edit else ADDR
        self.initial = 9 if edit else 0x11223344
        self.pending = None
        self.stats = Counter()
        self.reset()

    def reset(self):
        self.gain = self.initial
        self.limit = self.arrival = 0

    def get(self, step):
        value = dict(front=step["front"], rear=step["rear"], gain=self.gain,
                     limit=self.limit, arrival=self.arrival)
        key = next((k for k, addr in self.addr.items() if addr == step["addr"]), None)
        if step["data"] is not None and key not in ("gain", "limit"):
            key = None
        return key, value.get(key, 0)

    def advance(self, step):
        if step["reset"]:
            self.stats["reset"] += 1
            self.stats["cancel"] += self.pending is not None
            self.pending = None
            self.reset()
            return
        access = step["addr"], step["data"], step["strobes"]
        if self.pending is not None and self.pending != access:
            raise AssertionError((self.pending, access))
        if step["wait"]:
            self.stats["waiting"] += 1
            self.pending = access
        else:
            self.pending = None
            key, _ = self.get(step)
            if not key:
                self.stats["rejected"] += 1
            elif step["data"] is not None:
                self.stats["write_" + key] += 1
                old = getattr(self, key)
                setattr(self, key, clear_or_write(old, step["data"], step["strobes"], key == "limit"))
            else:
                self.stats["read_" + key] += 1
                if key == "arrival":
                    self.arrival = 0
        self.limit |= step["a"]
        self.arrival |= step["b"]
