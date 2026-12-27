"""Generate only the wiring. Comparator and record layout are hand-written XDL."""
from pathlib import Path

TOP = Path(__file__).resolve().parents[2] / "examples/sortnet/Sort8.xdl"


def join(items):
    if len(items) == 1:
        return items[0]
    mid = len(items)//2
    return f"cat({join(items[mid:])}, {join(items[:mid])})"


def render():
    lines = ["""// Generated with python3 -m experiments.sortnet.generate
module Sort8(
    in clk: clock, in rst: bit, in valid_in: bit, in size_in: uint[4],
    in keys_in: uint[32], in tags_in: uint[32],
    out valid_out: bit, out size_out: uint[4],
    out keys_out: uint[32], out tags_out: uint[32]
) {
    sync rising(clk) reset high(rst) {"""]

    def emit(line):
        lines.append("        " + line)

    updates = []
    lanes = range(8)
    for stage in (1, 2, 3):
        emit(f"reg valid{stage}: bit = 0")
        emit(f"reg size{stage}: uint[4] = 0")
        for i in lanes:
            emit(f"reg s{stage}_{i}: uint[12] = 0")
    lines.append("")
    for i in lanes:
        bounds = f"{4*i+3}, {4*i}"
        emit(f"inst lane{i} = Record(pad = size_in <= {i}, key = slice(keys_in, {bounds}),")
        emit(f"                    rank = {i}, tag = slice(tags_in, {bounds}))")
    wires = [f"lane{i}.item" for i in lanes]
    # Bitonic merges of size 2, 4 and 8. Each layer toggles a single index bit.
    schedule = [(2, 1), (4, 2), (4, 1), (8, 4), (8, 2), (8, 1)]
    for level, (width, stride) in enumerate(schedule, 1):
        lines.append("")
        emit(f"// Layer {level}, merge width {width}, distance {stride}")
        for pair, i in enumerate(i for i in lanes if not i & stride):
            j = i ^ stride
            name = f"cmp{level}_{pair}"
            emit(f"inst {name} = Exchange(a = {wires[i]}, b = {wires[j]})")
            lo, hi = f"{name}.lo", f"{name}.hi"
            wires[i], wires[j] = (hi, lo) if i & width else (lo, hi)
        if level % 2 == 0:
            stage = level//2
            prior = "_in" if stage == 1 else stage-1
            updates.append(f"next valid{stage} = valid{prior}")
            updates.append(f"next size{stage} = size{prior}")
            for i in lanes:
                updates.append(f"next s{stage}_{i} = {wires[i]}")
            wires = [f"s{stage}_{i}" for i in lanes]
    lines.append("")
    for i in lanes:
        emit(f"let out{i} = (valid3 & (size3 > {i})) ? {wires[i]} : 0")
    lines.append("")
    for update in updates:
        emit(update)
    lines.append("")
    emit("drive valid_out = valid3")
    emit("drive size_out = valid3 ? size3 : 0")
    for name, bits in (("keys", "10, 7"), ("tags", "3, 0")):
        value = join([f"slice(out{i}, {bits})" for i in lanes])
        emit(f"drive {name}_out = {value}")
    return "\n".join(lines) + "\n    }\n}\n"


if __name__ == "__main__":
    TOP.write_text(render())
