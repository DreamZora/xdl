"""Round 2 A. Fixed coordinates expand in Python. Signals remain hardware."""
from hashlib import sha256
import inspect

from ...example_history import ROOT as FROZEN_ROOT
from ...round1.indices.layout import View, pack
from ...syntax.verify_rtl import ROOT


# Whole-file identities of the explicit sources at be5cfb157fbe.
FROZEN = {
    "conv/TileQueue.xdl": "1e01483642c44d01bdae2e0730903dddff7f39e65f5a5de22f399bd70c80c019",
    "window/Window.xdl": "0bdecbb7e3a1fba7d95791ff3f87dcb6bf95d0f877336fd2fb20c054b987819f",
    "storage/mcu/ScratchRam.xdl": "4a39b384ee255f39f1c94509a7ac819506bb63187eb561d73d8e41b0aa2a1134",
}


class Plan:
    """Patch positions belong to the frozen comparison, not the Xumi syntax."""
    def __init__(self, path):
        self.path = FROZEN_ROOT / "examples" / path
        self.digest = FROZEN[path]
        self.lines = {}
        self.origins = {}
        self.banks = {}

    def row(self, line, key, text):
        if key in self.origins or line in self.lines:
            raise ValueError(f"duplicate {self.path.name}:{line} {key}")
        frame = inspect.currentframe().f_back
        if frame.f_code.co_name in ("bank", "read", "write"):
            frame = frame.f_back
        self.origins[key] = [line, frame.f_lineno]
        del frame
        self.lines[line] = f"        {text}\n".encode()

    def bank(self, name, shape, decl, read, write):
        if name in self.banks:
            raise ValueError(f"duplicate bank {name}")
        self.banks[name] = [decl, read, write]
        self.row(decl, name + ".shape", f"ram {name}: {shape}")

    def read(self, name, result, index):
        self.row(self.banks[name][1], name + ".read", f"port {result} = read_now({name}, {index})")

    def write(self, name, index, data, enable, mask=None):
        args = [index, data, enable] + ([] if mask is None else [mask])
        self.row(self.banks[name][2], name + ".write", f"write {name}({', '.join(args)})")

    def expand(self):
        src = self.path.read_bytes()
        if sha256(src).hexdigest() != self.digest:
            raise ValueError(f"stale baseline {self.path.name}")
        lines = src.splitlines(keepends=True)
        for name in self.banks:
            for op in ("read", "write"):
                if f"{name}.{op}" not in self.origins:
                    raise ValueError(f"missing {name}.{op}")
        for key, (n, template) in sorted(self.origins.items(), key=lambda item: item[1]):
            old = lines[n - 1]
            new = self.lines[n]
            if old != new:
                col = next((i for i, (a, b) in enumerate(zip(old, new)) if a != b),
                           min(len(old), len(new))) + 1
                raise ValueError(f"{self.path.name}:{n}:{col} {key} template:{template} "
                                 f"expected {old!r}, got {new!r}")
            lines[n - 1] = new
        return b"".join(lines)


def tile():
    plan = Plan("conv/TileQueue.xdl")
    for s, (prefix, port) in enumerate((("act", "a"), ("wt", "b"))):
        for i in range(4):
            offset = 4 * s + i
            name = prefix + str(i)
            plan.bank(name, "uint[32] depth 2", 16 + offset, 41 + offset, 58 + offset)
            plan.read(name, f"{port}{i}", "front")
            plan.write(name, "fill", port, f"w{i}")
        plan.row(51 + s, f"tail[{s}]", f"let {port}_last = short_k ? 0 : {port}3")
    columns = [View(name, (4,), 8, "lsb") for name in ("a0", "a1", "a2", "a_last")]
    for i in range(4):
        plan.row(33 + i, f"enable[{i}]", f"let w{i} = put & (bank == {i})")
        row = pack([column.at(i) for column in columns])
        plan.row(53 + i, f"A[{i},:]", f"let row{i} = {row}")
    for i, (port, wires) in enumerate((("a_tile", ["row0", "row1", "row2", "row3"]),
                                       ("b_tile", ["b0", "b1", "b2", "b_last"]))):
        plan.row(74 + i, port, f"drive {port} = pop ? {pack(wires)} : 0")
    plan.row(76, "wr_mask", "drive wr_mask = " + pack([f"w{i}" for i in range(4)]))
    return plan


def window():
    plan = Plan("window/Window.xdl")
    for i, (name, old, data, en) in enumerate((("recent", "previous", "pixel", "take"),
                                              ("older", "two_back", "previous", "take & (y >= 1)"))):
        plan.bank(name, "uint[P] depth W", 20 + i, 31 + i, 36 + i)
        plan.read(name, old, "x")
        plan.write(name, "x", data, en)
    rows = ["upper", "middle", "lower"]
    for r, (row, tap) in enumerate(zip(rows, ["two_back", "previous", "pixel"], strict=True)):
        lane = f"y >= {2-r} ? {tap} : 0" if r < 2 else tap
        plan.row(33 + r, f"row[{r}]", f"let {row} = cat({lane}, {row}_tail)")
        plan.row(42 + r, f"tail[{r}]", f"next {row}_tail = take ? slice({row}, 3 * P - 1, P) : {row}_tail")
    # Preserve the explicit parenthesization of this odd-sized concatenation.
    patch = pack([pack(rows[:2]), rows[2]])
    plan.row(49, "patch", f"next patch = put ? {patch} : patch")
    return plan


def scratch():
    plan = Plan("storage/mcu/ScratchRam.xdl")
    plan.bank("cells", "uint[32] depth 256 init DATA", 19, 22, 32)
    plan.read("cells", "word", "index")
    plan.write("cells", "slice(awaddr, 9, 2)", "wdata", "store & writable & !scan", "mask")
    strobe = View("wstrb", (4,), 1, "lsb")
    byte = View("wdata", (4,), 8, "lsb")
    plan.row(26, "zero", f"let zero = {byte.at(0)} & 0")
    for i in range(4):
        plan.row(27 + i, f"lane[{i}]", f"let b{i} = {strobe.at(i)} ? 255 : zero")
    plan.row(31, "mask", "let mask = " + pack([f"b{i}" for i in range(4)]))
    return plan
