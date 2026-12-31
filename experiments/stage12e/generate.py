"""Application policies stay in these templates, outside xumi_tools.topology."""

import argparse
from pathlib import Path

from xumi_tools.topology import Layout, RuntimeIndex, Source, pack, repeat

from ..irq_scale.generate import SOURCE as IRQ_DIR


def allocator() -> Source:
    """Reconstruct the published two-source policy without reading its Xumi."""
    shape = Layout((4, 3))
    names = ("a", "b")
    parts = tuple(enumerate(names))
    out = Source()
    out.emit(f"""module Allocator(
    in clk: clock, in rst: bit, in issue: uint[2], in retire: uint[2],
    in slot_a: uint[2], in slot_b: uint[2], in id_a: uint[3], in id_b: uint[3],
    in tag_a: uint[4], in tag_b: uint[4], in mask_a: uint[4], in mask_b: uint[4],
    out issued: uint[2], out freed: uint[2], out held: uint[{shape.bits}], out tokens: uint[8]
) {{
    sync rising(clk) reset high(rst) {{""", "interface")
    for row, name in parts:
        out.emit(f"        reg {name}: uint[{shape.lengths[row]}] = 0", "occupied", row)
    out.emit("""        reg grants: uint[2] = 0
        reg returns: uint[2] = 0""", "responses")
    for row, name in parts:
        out.emit(f"        ram notes_{name}: uint[4] depth {shape.lengths[row]}", "tags", row)
    for row, name in parts:
        out.emit(f"        let r{name} = slice(id_{name}, 1, 0)", "return_address", row)
    for key, prefix in (("used", "slot_"), ("was", "r")):
        for row, name in parts:
            depth = shape.lengths[row]
            local = Layout((depth,))
            entries = [local.at(name, 0, j) for j in shape.columns(row)]
            choice = RuntimeIndex(prefix + name, 2).select(entries, default=None if depth == 4 else "0")
            out.emit(f"        let {key}_{name} = {choice}", key, row)
    for row, name in parts:
        owner = ("" if row else "!") + f"bit_at(id_{name}, 2)"
        out.emit(f"        let drop_{name} = bit_at(retire, {row}) & {owner} & was_{name}", "retire", row)
    for row, name in parts:
        address = RuntimeIndex("slot_" + name, 2)
        valid = address.valid(shape.lengths[row])
        limit = "" if valid == "1" else f"{valid} & "
        out.emit(f"        let get_{name} = bit_at(issue, {row}) & {limit}"
                 f"(!used_{name} | (drop_{name} & (slot_{name} == r{name})))", "issue", row)
    for row, name in parts:
        out.emit(f"        port old_{name} = read_old(notes_{name}, r{name}, drop_{name})", "read", row)
    for row, name in parts:
        for j in shape.columns(row):
            out.emit(f"        let {name}{j} = (get_{name} & (slot_{name} == {j})) | "
                     f"(bit_at({name}, {j}) & !(drop_{name} & (r{name} == {j})))", "held", row, j)
    for row, name in parts:
        out.emit(f"        write notes_{name}(slot_{name}, tag_{name}, get_{name}, mask_{name})", "write", row)
    for row, name in parts:
        word = pack(f"{name}{j}" for j in shape.columns(row))
        out.emit(f"        next {name} = {word}", "update", row)
    out.emit(f"""        next grants = cat(get_b, get_a)
        next returns = cat(drop_b, drop_a)
        drive issued = grants
        drive freed = returns
        drive held = {pack(names)}
        drive tokens = cat(bit_at(returns, 1) ? old_b : 0, bit_at(returns, 0) ? old_a : 0)
    }}
}}""", "outputs")
    return out


def _priority(pairs, default):
    return " :\n            ".join([*(f"{condition} ? {value}" for condition, value in pairs), default])


def bank() -> Source:
    out = Source()
    out.emit("""module IrqBank(
    in clk: clock, in rst: bit, in events: uint[32], in take: bit,
    in configure: bit, in mask: uint[32],
    out pending: uint[32], out enabled: uint[32], out irq: bit, out winner: uint[5]
) {
    sync rising(clk) reset high(rst) {
        reg enables: uint[32] = 0""", "interface")
    signals = Layout((32,))
    indices = signals.columns(0)
    marked = pack(f"line{i}.pending" for i in indices)
    out.emit(f"        let marked = {marked}\n        let active = marked & enables", "mask")
    selected = _priority(((signals.at("active", 0, i), i) for i in indices), "slice(events, 4, 0) & 0")
    out.emit(f"        let selected = {selected}", "priority")
    for i in indices:
        pulse = signals.at("events", 0, i)
        out.emit(f"        inst line{i} = IrqCell(clk = clk, rst = rst, pulse = {pulse},\n"
                 f"                              take = take & (selected == {i}))", "line", i)
    out.emit("""        next enables = configure ? mask : enables
        drive pending = marked
        drive enabled = enables
        drive irq = active != 0
        drive winner = selected
    }
}""", "outputs")
    return out


def tree(groups: int) -> Source:
    selector = RuntimeIndex("bank", 5)
    selector.valid(groups)
    indices = repeat(groups)
    out = Source()
    out.emit("""module IrqTree(
    in clk: clock, in rst: bit, in bank: uint[5],
    in configure: bit, in mask: uint[32], in claim: bit,""", "interface")
    for i in indices:
        out.emit(f"    in events{i}: uint[32],", "input", i)
    out.emit("""    out pending: uint[32], out enabled: uint[32],
    out irq: bit, out winner: uint[10], out accepted: bit
) {
    sync rising(clk) reset high(rst) {""", "outputs_header")
    requests = " | ".join(f"group{i}.irq" for i in indices)
    out.emit(f"        let any_irq = {requests}\n        let grant = any_irq & claim", "grant")
    chosen = _priority(((f"group{i}.irq", i) for i in indices), "bank & 0")
    lane = _priority(((f"group{i}.irq", f"group{i}.winner") for i in indices), "0")
    out.emit(f"        let chosen = {chosen}\n        let lane = {lane}", "priority")
    for i in indices:
        out.emit(f"        inst group{i} = IrqBank(clk = clk, rst = rst, events = events{i},\n"
                 f"                               configure = configure & (bank == {i}), mask = mask,\n"
                 f"                               take = grant & (chosen == {i}))", "group", i)
    for key in ("pending", "enabled"):
        select = selector.select([f"group{i}.{key}" for i in indices], default="0", indent=12)
        out.emit(f"        drive {key} = {select}", key)
    out.emit("""        drive irq = any_irq
        drive winner = cat(chosen, lane)
        drive accepted = grant
    }
}""", "outputs")
    return out


def interrupt_project(folder: Path, groups: int):
    tree(groups).write(folder / "IrqTree.xum")
    bank().write(folder / "IrqBank.xum")
    (folder / "IrqCell.xum").write_bytes((IRQ_DIR / "IrqCell.xum").read_bytes())


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("directory", type=Path)
    cli.add_argument("--groups", type=int, default=3, choices=range(1, 33))
    args = cli.parse_args()
    args.directory.mkdir(parents=True, exist_ok=True)
    if any(args.directory.iterdir()):
        cli.error("expected an empty directory")
    allocator().write(args.directory / "Allocator.xum")
    interrupt_project(args.directory, args.groups)


if __name__ == "__main__":
    main()
