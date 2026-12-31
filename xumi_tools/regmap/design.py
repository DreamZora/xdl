"""Generate a stateful local endpoint without prescribing a bus protocol."""
from . import Map


def _or(terms):
    """Keep generated expression depth logarithmic for large address tables."""
    if not terms:
        return "0"
    if len(terms) == 1:
        return terms[0]
    mid = len(terms) // 2
    return f"({_or(terms[:mid])} | {_or(terms[mid:])})"


def design(table: Map) -> str:
    inputs = ["in clk: clock", "in rst: bit", "in req: bit", "in wr: bit",
              "in addr: uint[32]", "in wdata: uint[32]", "in wstrb: uint[4]", "in ready: bit"]
    outputs = ["out ack: bit", "out err: bit", "out rdata: uint[32]"]
    regs, logic, updates, drivers = [], [], [], []
    selects, writes, reads = [], [], []
    logic.append("let complete = req & ready")
    if any(r.writable for r in table.registers):
        lanes = [f"repeat(bit_at(wstrb, {i}), 8)" for i in range(4)]
        logic.append(f"let strobes = cat(cat({lanes[3]}, {lanes[2]}), cat({lanes[1]}, {lanes[0]}))")
    if any(r.width < 32 for r in table.registers):
        logic.append("let zero: bit = 0")

    for r in table.registers:
        name = r.name
        word = f"uint[{r.width}]"
        select = f"at_{name}"
        selects.append(select)
        logic.append(f"let {select} = addr == {r.offset}")
        if r.writable:
            writes.append(select)
            logic.append(f"let mask_{name} = slice(strobes, {r.width-1}, 0)")
            logic.append(f"let data_{name} = slice(wdata, {r.width-1}, 0) & mask_{name}")
        if r.access == "ro":
            value = f"hw_{name}"
            inputs.append(f"in {value}: {word}")
        else:
            value = f"r_{name}"
            outputs.append(f"out q_{name}: {word}")
            regs.append(f"reg {value}: {word} = {r.reset}")
            drivers.append(f"drive q_{name} = {value}")
            if r.access == "rw":
                retained = f"({value} & (mask_{name} ^ {r.mask}))"
                expr = f"complete & wr & {select} ? ({retained} | data_{name}) : {value}"
            else:
                inputs.append(f"in set_{name}: {word}")
                if r.access == "rc":
                    prior = f"complete & !wr & {select} ? 0 : {value}"
                else:
                    prior = f"complete & wr & {select} ? ({value} & (data_{name} ^ {r.mask})) : {value}"
                expr = f"({prior}) | set_{name}"
            updates.append(f"next {value} = {expr}")
        data = value if r.width == 32 else f"cat(repeat(zero, {32 - r.width}), {value})"
        logic.append(f"let read_{name} = {select} ? {data} : 0")
        reads.append(f"read_{name}")
    logic.append(f"let allowed: bit = wr ? {_or(writes)} : {_or(selects)}")
    drivers.extend(("drive ack = complete", "drive err = complete & !allowed",
                    f"drive rdata = complete & !wr ? {_or(reads)} : 0"))
    ports = ",\n    ".join(inputs + outputs)
    body = "\n".join(f"        {line}" for line in regs + logic + updates + drivers)
    return (f"module {table.module}(\n    {ports}\n) {{\n"
            f"    sync rising(clk) reset high(rst) {{\n{body}\n    }}\n}}\n")
