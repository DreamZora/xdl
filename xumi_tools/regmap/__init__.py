"""A single explicit table for local register transactions and software access."""
from dataclasses import dataclass
from pathlib import Path
import re
import tomllib

# Only the module itself is emitted as a bare identifier in Xumi. Register names
# are always prefixed, so names such as "reset" are safe in the table.
RESERVED = frozenset("""
module inst in out pos where const domain none async sync rising falling both
reset high low latch follow reg let state step if else comb emit next drive clock
bit uint async_sync sync_level ram depth port read_old read_new read_now write
channel event_bridge async_fifo from to send accept bit_at slice cat
""".split())


@dataclass(frozen=True)
class Register:
    name: str
    offset: int
    access: str
    width: int
    reset: int

    @property
    def mask(self):
        return (1 << self.width) - 1

    @property
    def writable(self):
        return self.access in ("rw", "w1c")


@dataclass(frozen=True)
class Map:
    module: str
    registers: tuple[Register, ...]


def _name(value, key):
    if not isinstance(value, str) or not re.fullmatch(r"[a-z][a-z0-9]*(?:_[a-z0-9]+)*", value):
        raise ValueError(f"{key}: expected a lower snake_case identifier")
    return value


def _number(value, key, first, last):
    if type(value) is not int or not first <= value <= last:
        raise ValueError(f"{key}: expected an integer in {first}..{last}")
    return value


def load(path: Path) -> Map:
    with path.open("rb") as stream:
        source = tomllib.load(stream)
    if source.keys() != {"module", "register"}:
        raise ValueError("expected only module and [[register]] entries")
    module = _name(source["module"], "module")
    if module in RESERVED:
        raise ValueError(f"module: reserved Xumi name {module!r}")
    rows = source["register"]
    if not isinstance(rows, list) or not rows:
        raise ValueError("expected at least one [[register]]")
    registers = []
    names, addresses = {}, {}
    for index, row in enumerate(rows):
        key = f"register[{index}]"
        if not isinstance(row, dict) or not {"name", "offset", "access"} <= row.keys():
            raise ValueError(f"{key}: expected name, offset and access")
        extra = row.keys() - {"name", "offset", "access", "width", "reset"}
        if extra:
            raise ValueError(f"{key}: unknown key(s): {', '.join(sorted(extra))}")
        name = _name(row["name"], f"{key}.name")
        offset = _number(row["offset"], f"{key}.offset", 0, 0xffff_ffff)
        if offset % 4:
            raise ValueError(f"{key}.offset: {offset:#x} is not word aligned")
        if name in names:
            raise ValueError(f"{key}.name: {name} already used by {names[name]}")
        if offset in addresses:
            raise ValueError(f"{key}.offset: {offset:#x} overlaps {addresses[offset]}")
        names[name] = key
        addresses[offset] = key
        access = row["access"]
        if access not in ("ro", "rw", "w1c", "rc"):
            raise ValueError(f"{key}.access: expected ro, rw, w1c or rc")
        if access == "ro" and "reset" in row:
            raise ValueError(f"{key}.reset: ro reads a live input and has no reset value")
        width = _number(row.get("width", 32), f"{key}.width", 1, 32)
        reset = _number(row.get("reset", 0), f"{key}.reset", 0, (1 << width) - 1)
        registers.append(Register(name, offset, access, width, reset))
    return Map(module, tuple(registers))
