"""Pin the old stimuli but derive expected values without using a compiler or RTL."""

from dataclasses import dataclass
import json
from pathlib import Path

from ...syntax import check_fifo, check_ram

SOURCES = Path(__file__).resolve().parents[3] / "examples/storage"
MODES = ("read_old", "read_new", "read_now")


def word(value, known):
    return dict(value=value, known=known)


def ram(width, depth, mode, inputs):
    """Merge value and known bits separately. Zero is known even on a bad address."""
    if mode not in MODES:
        raise ValueError(mode)
    full = (1 << width) - 1
    zero = word(0, full)
    cells = [word(0, 0) for _ in range(depth)]
    q = None
    for pins in inputs:
        r, w = pins["raddr"], pins["waddr"]
        old = cells[r] if r < depth else zero
        before = dict(q=old) if mode == "read_now" else q
        if not pins["rst"] and pins["we"] and w < depth:
            mask = pins["mask"]
            cells[w] = word((cells[w]["value"] & ~mask) | (pins["wdata"] & mask),
                            cells[w]["known"] | mask)
        new = cells[r] if r < depth else zero
        if mode == "read_now":
            q = dict(q=new)
        elif pins["rst"]:
            q = dict(q=zero)
        elif pins["re"]:
            q = dict(q=old if mode == "read_old" else new)
        yield dict(inputs=pins, before=before, after=q)


def fifo(width, depth, inputs):
    """Index the history of accepted offers by the number of actual departures."""
    accepted = []
    delivered = 0
    stalled = None

    def observe(ready):
        used = len(accepted) - delivered
        return dict(ready_in=word(int(used < depth or ready), 1),
                    valid_out=word(int(used > 0), 1),
                    data_out=word(accepted[delivered] if used else 0, (1 << width) - 1),
                    used=word(used, (1 << depth.bit_length()) - 1))

    for n, pins in enumerate(inputs):
        ready = pins["ready_out"]
        before = observe(ready) if n else None
        if pins["rst"]:
            accepted.clear()
            delivered = 0
            stalled = None
        else:
            if before is None:
                raise ValueError("FIFO trace must begin with reset")
            offer, data = pins["valid_in"], pins["data_in"]
            if stalled is not None and (not offer or stalled != data):
                raise ValueError(f"sample {n + 1}: producer changed a blocked offer")
            pop = ready and before["valid_out"]["value"]
            push = offer and before["ready_in"]["value"]
            delivered += pop
            if push:
                accepted.append(data)
            stalled = data if offer and not push else None
        yield dict(inputs=pins, before=before, after=observe(ready))


@dataclass(frozen=True)
class Case:
    mode: str
    width: int
    depth: int

    @property
    def name(self):
        return f"{self.mode}_W{self.width}_D{self.depth}"

    @property
    def top(self):
        return "Fifo" if self.mode == "fifo" else "Ram"

    @property
    def params(self):
        return dict(W=self.width, D=self.depth)

    @property
    def ports(self):
        if self.mode == "fifo":
            return (dict(rst=1, valid_in=1, data_in=self.width, ready_out=1),
                    dict(ready_in=1, valid_out=1, data_out=self.width, used=self.depth.bit_length()))
        address = max(1, (self.depth - 1).bit_length())
        return (dict(rst=1, re=1, raddr=address, we=1, waddr=address,
                     wdata=self.width, mask=self.width), dict(q=self.width))

    def source(self, folder=SOURCES, *, suffix=".xum"):
        source = (folder / f"{self.top.lower()}{suffix}").read_text()
        return source if self.mode == "fifo" else check_ram.select_mode(source, self.mode)

    def rows(self):
        w, d = self.width, self.depth
        if self.mode == "fifo":
            # Old vectors also carry expected outputs. Keep only the producer's inputs.
            return list(fifo(w, d, (row[0] for row in check_fifo.vectors(w, d))))
        names, _ = self.ports
        inputs = (dict(zip(names, row, strict=True)) for row in check_ram.stimuli(w, d))
        return list(ram(w, d, self.mode, inputs))


def cases():
    for w in (1, 8, 17):
        for d in (1, 3, 5, 8, 9):
            for mode in MODES:
                yield Case(mode, w, d)
        for d in (1, 2, 3, 5, 8, 9, 16):
            yield Case("fifo", w, d)


def export(root, case, rows):
    path = root / case.name
    path.mkdir(exist_ok=True, parents=True)
    (path / f"{case.top}.xum").write_text(case.source())
    inputs, outputs = case.ports
    meta = dict(top=case.top, params=case.params, inputs=inputs, outputs=outputs,
                clock="clk", edge="rising", samples=len(rows))
    (path / "case.json").write_text(json.dumps(meta, indent=2) + "\n")
    with (path / "inputs.jsonl").open("w") as stimuli, (path / "oracle.jsonl").open("w") as oracle:
        for i, row in enumerate(rows, 1):
            # Keep --sim input unchanged. Xs have no integer representation in --sim.
            print(json.dumps(dict(inputs=row["inputs"])), file=stimuli)
            print(json.dumps(dict(sample=i, before=row["before"], after=row["after"])), file=oracle)
