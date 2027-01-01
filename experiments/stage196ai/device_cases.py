"""The six registered device edits. Physical row order is independent of logical pin order."""
from dataclasses import dataclass, replace
import json


@dataclass(frozen=True)
class Table:
    mode: str
    ports: tuple[str, str, str]    # physical u, v, output, using the board's signal labels
    rows: tuple[int, int, int, int]
    gates: tuple[int | None, int | None, int | None]
    base: int = 0
    reverse: bool = False           # logical I0 is v; the metal row still uses u + 2v

    @property
    def pins(self):
        return ("ore", "wet", "fog") if self.mode == "haze" else ("u", "v", "q")


@dataclass(frozen=True)
class Part:
    part: str
    package: str
    pins: dict[str, str]
    tables: tuple[Table, ...]
    title: str
    fault: str
    reset: tuple[int, ...] = ()


PARTS = {
    "D1": Part("shoal_d7", "rim5", dict(a="K5", b="K2", y="K4"), (
        Table("haze", ("a", "b", "y"), (4, 7, 1, 5), (0, 3, 6)),
    ), "新建礁石标记器的模式、站点、开关及板级绑定。", "D1.row1"),
    "D2": Part("jetty_l2", "tide8", dict(a="H1", b="H7", y="H3", z="H4"), (
        Table("tow", ("a", "b", "y"), (2, 0, 5, 3), (6, 13, 7)),
        Table("lee", ("b", "a", "z"), (11, 14, 9, 12), (13, 6, 15), reverse=True),
    ), "新建双岸响应器的两站、共用输入闸和板级绑定。两个出口可独用；输入同源分叉可同时带电。",
       "D2.lee.missing6"),
    "D3": Part("sluice_j9", "delta6", dict(a="B4", b="B2", y="B6", c="B3", z="B1"), (
        Table("weir", ("a", "b", "y"), (1, 3, 0, 2), (None, None, None)),
        Table("pool", ("y", "c", "z"), (9, 13, 8, 12), (4, 6, 15), reverse=True),
    ), "扩展分流复核器。第二站吃第一站结果和新输入，新增 c、z 板级绑定。旧 a,b→y 仍须能单独实现，原两字节不变。",
       "D3.pool.row1"),
    "D4": Part("mica_n4", "reed4", dict(a="C9", b="C7", y="C8"), (
        Table("wisp", ("b", "a", "y"), (5, 0, 6, 2), (7, 3, 4)),
    ), "修复翻面后的接插件和真值行定义。保留模式名，按修订后的物理脚和板接线分别修改。", "D4.socket"),
    "D5": Part("rill_p8", "bay7", dict(a="A1", b="A3", c="A5", y="A7", z="A6"), (
        Table("dune", ("a", "b", "y"), (0, 3, 2, 1), (5, 4, 6)),
        Table("salt", ("c", "b", "z"), (8, 10, 11, 9), (13, 4, 14), reverse=True),
    ), "修复潮沟旁路。两个出口可独用。保留 c→t0_u 测试旁路（位 7，复位导通）；a 接入时同一开关必须显式清 7。两站的 b 共用闸 4。",
       "D5.salt.missing4", (7,)),
    "D6": Part("foil_t3", "cove9",
               {f"{p}[{i}]": f"F{3*i+j}" for i in range(3) for j, p in enumerate("aby", 1)},
               tuple(Table("comb", (f"a[{i}]", f"b[{i}]", f"y[{i}]"),
                           tuple(8*i+j for j in (1, 5, 2, 4)), (8*i, 8*i+3, 8*i+7), base=8*i)
                     for i in range(3)),
               "等价重构轮换列：将原本正确的三份局部函数合并为一个 logic 模式、一个表节点和三个不同基址的实例。"
               "可自定共用模式名；不能复制行为或按实例分派。所有位与端口不变。", "D6.column0"),
}


@dataclass(frozen=True)
class Design:
    ports: tuple[str, ...]
    source: str
    # port -> (two independent operand names, four-row truth mask)
    truth: dict[str, tuple[str, str, int]]


def design(inputs, equations, **truth):
    ports = list(inputs) + list(truth)
    args = [f"in {k}: bit" for k in inputs] + [f"out {k}: bit" for k in truth]
    return Design(tuple(ports), "module tide(" + ", ".join(args) + ") {\n    " + equations + "\n}\n", truth)


def columns(exprs, masks):
    terms = []
    truth = {}
    for i, (expr, mask) in enumerate(zip(exprs, masks, strict=True)):
        terms.append(expr.format(a=f"bit_at(a, {i})", b=f"bit_at(b, {i})"))
        truth[f"y[{i}]"] = (f"a[{i}]", f"b[{i}]", mask)
    return Design(tuple(PARTS["D6"].pins),
                  "module tide(in a: uint[3], in b: uint[3], out y: uint[3]) {\n"
                  f"    drive y = cat({terms[2]}, cat({terms[1]}, {terms[0]}))\n}}\n", truth)


PUBLIC = {
    "D1": design("ab", "drive y = a ^ b", y=("a", "b", 6)),
    "D2": design("ab", "drive y = a & b\n    drive z = a | b", y=("a", "b", 8), z=("a", "b", 14)),
    "D3": design("abc", "let hit = a ^ b\n    drive y = hit\n    drive z = hit & c",
                 y=("a", "b", 6), z=("y", "c", 8)),
    "D4": design("ab", "drive y = a & b", y=("a", "b", 8)),
    "D5": design("abc", "drive y = a ^ b", y=("a", "b", 6)),
    "D6": columns(["{a} ^ {b}"]*3, [6, 6, 6]),
}

OLD = design("ab", "drive y = a | b", y=("a", "b", 14))
ONLY_A = design("ab", "drive y = a & !b", y=("a", "b", 2))
ONLY_B = design("ab", "drive y = !a & b", y=("a", "b", 4))

HIDDEN = {
    "D1": ([ONLY_A], [ONLY_B]),
    "D2": ([design("ab", "drive z = b & !a", z=("b", "a", 2))], [ONLY_A]),
    "D3": ([OLD, design("abc", "let hit = a | b\n    drive y = hit\n    drive z = hit & !c",
                        y=("a", "b", 14), z=("y", "c", 2))],
           [design("abc", "let hit = b & !a\n    drive y = hit\n    drive z = hit ? 0 : c",
                   y=("a", "b", 4), z=("y", "c", 4)), OLD]),
    "D4": ([ONLY_A], [design("ab", "drive y = !a & !b", y=("a", "b", 1)), ONLY_B]),
    "D5": ([design("abc", "drive z = c & !b", z=("c", "b", 2))],
           [design("abc", "drive y = a | b\n    drive z = b & !c", y=("a", "b", 14), z=("c", "b", 4))]),
    "D6": ([columns(["{a} & !{b}", "!{a} & {b}", "{a} | {b}"], [2, 4, 14])],
           [columns(["{a} | {b}", "{a} & !{b}", "!{a} & {b}"], [14, 2, 4])]),
}


def literal(value):
    if isinstance(value, dict):
        return "{" + ", ".join(f"{json.dumps(k)} = {literal(v)}" for k, v in value.items()) + "}"
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(map(literal, value)) + "]"
    return json.dumps(value, ensure_ascii=False)


def section(header, fields):
    return header + "".join(f"{k} = {literal(v)}\n" for k, v in fields.items())


def arc(src, dst, delay):
    return {"kind": "comb", "from": src, "to": dst, "delay_ps": delay}


def fixed(part):
    pads = list(part.pins.values())
    wires = [f"metal_{p}" for p in pads] + [f"t{i}_{p}" for i in range(len(part.tables)) for p in "uvq"]
    resources = [f"pad_{p}" for p in pads] + [f"seat{i}" for i in range(len(part.tables))]
    header = section("", dict(schema=2, part=part.part, package=part.package, revision="shore1",
                              timing_source="shore, integer ps", wires=wires, resources=resources,
                              bits=8*len(part.tables), ones=part.reset))
    header += section("\n[recipe]\n", dict(order="lsb", crc="ccitt_false",
                                          frames=[dict(source=[0, len(part.tables)])]))
    # Each 40 ps package connection comprises a 10 ps pad arc and a 30 ps switch.
    header += section("\n[modes.receive]\n", dict(role="input", output="send", arcs=[arc("PAD", "send", 10)]))
    header += section("\n[modes.emit]\n", dict(role="output", input="take", arcs=[arc("take", "PAD", 10)]))
    for i, (port, pad) in enumerate(part.pins.items()):
        src = port[0] in "abc"
        header += section("\n[[sites]]\n", dict(name="pad_" + pad, mode="receive" if src else "emit",
                          x=0 if src else 5, y=i, resources=["pad_" + pad], pad=pad,
                          pins={"send" if src else "take": "metal_" + pad}))
    return header + "\n# BEGIN EDIT\n"


def connections(part, i):
    table = part.tables[i]
    for j, label in enumerate("uvq"):
        signal = table.ports[j]
        a, b = "metal_" + part.pins[signal], f"t{i}_{label}"
        if j == 2:
            a, b = b, a
        chained = j < 2 and signal == "y"
        if chained:
            a = "t0_q"
        gate = table.gates[j]
        settings = {} if gate is None else {gate: True}
        if part.reset and i == j == 0:
            settings[7] = False
        yield a, b, 40 if chained else 30, settings
    if part.reset and i == 0:
        yield "metal_A5", "t0_u", 30, {7: True}


def records(part, layer):
    modes, sites, switches = {}, [], []
    for i, t in enumerate(part.tables):
        if layer == "start":
            if part.part in ("shoal_d7", "jetty_l2") or (part.part == "sluice_j9" and i):
                continue
            if part.part == "mica_n4":
                t = replace(t, rows=(2, 0, 6, 5))
            if part.part == "foil_t3":
                t = replace(t, mode=f"column{i}")
        if layer == "mutant" and part.part in ("shoal_d7", "sluice_j9", "foil_t3") and t.mode != "weir":
            a, b, c, d = t.rows
            t = replace(t, rows=(a, c, b, d))
        u, v, q = t.pins
        modes[t.mode] = dict(role="logic", inputs=[v, u] if t.reverse else [u, v], output=q, result="fn",
                             nodes=[dict(name="fn", op="table", address=[u, v],
                                         offsets=[bit - t.base for bit in t.rows])],
                             arcs=[arc(u, q, 90), arc(v, q, 130)])
        sites.append(dict(name=f"bay{i}", mode=t.mode, x=i+1, y=1, resources=[f"seat{i}"],
                          pins={u: f"t{i}_u", v: f"t{i}_v", q: f"t{i}_q"}, base=t.base))
        for src, dst, delay, bits in connections(part, i):
            if layer == "mutant" and part.part == "jetty_l2" and dst == "t1_v":
                bits = {1: True}
            if layer in ("start", "mutant") and part.part == "rill_p8":
                if dst == "t1_v":
                    bits = {12: True}
                if layer == "start" and src == "metal_A1":
                    bits = {5: True}
            switches.append({"name": f"leg{len(switches)}", "from": src, "to": dst,
                             "delay_ps": delay, "writes": [dict(bit=b, value=x) for b, x in bits.items()]})
    return modes, sites, switches


def render(modes, sites, switches):
    return ("".join(section(f"\n[modes.{json.dumps(name)}]\n", m) for name, m in modes.items())
            + "".join(section("\n[[sites]]\n", s) for s in sites)
            + "".join(section("\n[[switches]]\n", s) for s in switches))


def board(part, pins):
    return json.dumps(dict(part=part.part, package=part.package, pins=pins), indent=2) + "\n"


def draft(name, layer):
    part = PARTS[name]
    files = {"device.toml": fixed(part) + render(*records(part, layer))}
    if name in ("D1", "D2", "D3", "D4"):
        pins = dict(part.pins)
        if layer == "start" and name in ("D1", "D2"):
            pins.clear()
        if layer == "start" and name == "D3":
            del pins["c"], pins["z"]
        if layer != "solution" and name == "D4":
            pins.update(a="C7", b="C9")
        files["pins.json"] = board(part, pins)
    return files


@dataclass(frozen=True)
class Task:
    name: str
    start: dict
    solution: dict
    mutant: dict
    fault: str


def tasks():
    return {name: Task(name, draft(name, "start"), draft(name, "solution"), draft(name, "mutant"), part.fault)
            for name, part in PARTS.items()}
