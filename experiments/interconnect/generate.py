"""Materialize ordinary Xumi files, plus their software-visible byte map."""
import argparse
from dataclasses import dataclass
import json
from pathlib import Path
import re
from string import Template

from ..example_history import ROOT

# The archived generators share a string.Template schema, not xumi expand.
EXAMPLES = ROOT / "examples"
HERE = EXAMPLES / "interconnect"
FORWARD = dict(awvalid=1, awaddr=32, awprot=3, wvalid=1, wdata=32, wstrb=4,
               bready=1, arvalid=1, araddr=32, arprot=3, rready=1)
REVERSE = dict(awready=1, wready=1, bvalid=1, bresp=2, arready=1,
               rvalid=1, rdata=32, rresp=2)
TRACE = dict(retire=1, pc=32, insn=32, next_pc=32, rd_we=1, rd=5, rd_data=32,
             mem_addr=32, rmask=4, wmask=4, mem_data=32, fault=3)
CLOCKS = "clk = clk, rst = rst"


@dataclass(frozen=True)
class Window:
    name: str
    base: int
    size: int

    def decode(self):
        end = self.base + self.size
        lo = f"!(choose_addr < {self.base})"
        return lo if end == 1 << 32 else f"{lo} & (choose_addr < {end})"


@dataclass(frozen=True)
class Config:
    masters: int
    targets: tuple[Window, ...]
    policy: str = "rr"

    def __post_init__(self):
        if type(self.masters) is not int or self.masters not in (1, 2):
            raise ValueError("expected 1 or 2 masters")
        if self.policy not in ("rr", "fixed") or not self.targets:
            raise ValueError("expected rr or fixed and at least one target")
        for i, w in enumerate(self.targets):
            if not re.fullmatch("[A-Z][A-Z0-9_]*", w.name):
                raise ValueError(f"s{i}: invalid window name {w.name!r}")
            if (type(w.base) is not int or type(w.size) is not int
                    or w.base < 0 or w.size <= 0 or w.base + w.size > 1 << 32):
                raise ValueError(f"s{i} {w.name}: invalid 32-bit byte range")
            for j, old in enumerate(self.targets[:i]):
                if w.name == old.name:
                    raise ValueError(f"s{i} duplicates s{j} name {w.name}")
                if w.base < old.base + old.size and old.base < w.base + w.size:
                    raise ValueError(f"s{i} {w.name} overlaps s{j} {old.name}")


def config(name):
    if name == "single":
        return Config(1, (Window("IO", 0x1000, 16),))
    if name in ("dual", "cpu", "fixed", "moved"):
        targets = (Window("ROM", 0x80000000, 256), Window("RAM", 0x80000100, 256),
                   Window("IO", 0x2000 if name == "moved" else 0x1000, 16))
        return Config(2, targets, "fixed" if name == "fixed" else "rr")
    if re.fullmatch(r"banks[1-9][0-9]*", name):
        count = int(name[5:])
        if count <= 49:  # Largest materialized case of this S series.
            return Config(2, tuple(Window(f"BANK{i}", 0x1000+i*16, 16) for i in range(count)))
    raise ValueError(f"unknown configuration {name}")


def ports(spec):
    lines = []
    for prefix, direction, fields in spec:
        for p, width in fields.items():
            kind = "bit" if width == 1 else f"uint[{width}]"
            lines.append(f"    {direction} {prefix}{p}: {kind}")
    return ",\n".join(lines)


def instance(name, module, bindings):
    args = ",\n            ".join([CLOCKS, *[f"{p} = {ref}" for p, ref in bindings.items()]])
    return f"        inst {name} = {module}(\n            {args}\n        )"


def fabric(cfg):
    spec, queues, drivers = [], [], []
    for i in range(cfg.masters):
        m = f"m{i}_"
        spec.extend([(m, "in", FORWARD), (m, "out", REVERSE)])
        mine = "owner" if i else "!owner"
        queues.append(instance(f"box{i}", "AxiInbox", {
            **{p: m+p for p in FORWARD}, "take": f"arb.take{i}",
            "return_read": f"reply & {mine} & !writing",
            "return_write": f"reply & {mine} & writing",
            "code": "code", "value": "value",
        }))
        drivers.extend(f"        drive {m}{p} = box{i}.{p}" for p in REVERSE)

    selection = []
    for field in ("writing", "addr", "prot", "data", "mask", "bready", "rready"):
        if field.endswith("ready"):
            lhs, src, cond = "upstream_" + field, "m{}_" + field, "owner"
        else:
            lhs, src, cond = "choose_" + ("write" if field == "writing" else field), "box{}." + field, "arb.take1"
        rhs = (f"{cond} ? {src.format(1)} : " if cfg.masters == 2 else "") + src.format(0)
        selection.append(f"        let {lhs} = {rhs}")

    routes, decode, updates = [], [], []
    for i, window in enumerate(cfg.targets):
        s = f"s{i}_"
        spec.extend([(s, "out", FORWARD), (s, "in", REVERSE)])
        routes.append(f"        reg route{i}: bit = 0")
        decode.append(f"        let hit{i} = {window.decode()}  // {window.name}")
        updates.append(f"        next route{i} = issue ? hit{i} : route{i}")
    indices = range(len(cfg.targets))
    decode.append("        let mapped = " + " | ".join(f"hit{i}" for i in indices))
    mux, leaf = leaf_routes(indices)
    drivers.extend(leaf)
    template = Template((HERE / "Fabric.xdl.in").read_text())
    return template.substitute(ports=ports(spec), routes="\n".join(routes),
                               queues="\n".join(queues), mode=1 if cfg.policy == "rr" else 2,
                               second="box1.pending" if cfg.masters == 2 else "0",
                               selection="\n".join(selection), decode="\n".join(decode),
                               mux="\n".join(mux), route_state="\n".join(updates),
                               drivers="\n".join(drivers))


def leaf_routes(indices):
    """Drive each selected leaf and return only its own response."""
    drivers, mux = [], []
    for i in indices:
        s = f"s{i}_"
        drivers.append("")
        for ch, fields in (("aw", dict(addr="address", prot="protection")),
                           ("w", dict(data="word", strb="strobe")),
                           ("ar", dict(addr="address", prot="protection"))):
            valid = f"route{i} & send_{ch}"
            drivers.append(f"        drive {s}{ch}valid = {valid}")
            for pin, source in fields.items():
                drivers.append(f"        drive {s}{ch}{pin} = ({valid}) ? {source} : 0")
        for ch in ("b", "r"):
            drivers.append(f"        drive {s}{ch}ready = route{i} & get_{ch}")
    for pin in REVERSE:
        terms = " :\n            ".join(f"route{i} ? s{i}_{pin}" for i in indices)
        mux.append(f"        let target_{pin} = {terms} : 0")
    return mux, drivers


def harness(cfg, processor, *, trace=TRACE, core_inputs=None):
    top = "CoreFabric" if processor else "BankFabric"
    spec, children, bindings, drivers = [], [], {}, []
    for i in range(cfg.masters):
        m = f"m{i}_"
        core_link = processor and i == 0
        spec.extend([(m, "out" if core_link else "in", FORWARD), (m, "out", REVERSE)])
        bindings.update({m+p: ("core." if core_link else m) + p for p in FORWARD})
        drivers.extend(f"        drive {m}{p} = fabric.{m}{p}" for p in REVERSE)
        if core_link:
            spec.append(("", "out", trace))
            pins = {p: "fabric."+m+p for p in REVERSE}
            if core_inputs:
                spec.append(("", "in", core_inputs))
                pins.update({p: p for p in core_inputs})
            children.append(instance("core", "CoreAxi", pins))
            drivers.extend(f"        drive {m}{p} = core.{p}" for p in FORWARD)
            drivers.extend(f"        drive {p} = core.{p}" for p in trace)
    for i in range(len(cfg.targets)):
        s = f"s{i}_"
        if processor:
            spec.extend([(s, "out", FORWARD), (s, "in", REVERSE)])
            drivers.extend(f"        drive {s}{p} = fabric.{s}{p}" for p in FORWARD)
        else:
            children.append(instance(f"b{i}", "Bank", {p: "fabric."+s+p for p in FORWARD}))
        bindings.update({s+p: (s if processor else f"b{i}.") + p for p in REVERSE})
    children.insert(0, instance("fabric", "Fabric", bindings))
    lines = [f"module {top}(", "    in clk: clock, in rst: bit,", ports(spec), ") {",
             "    sync rising(clk) reset high(rst) {", *children, "", *drivers, "    }", "}"]
    return top, "\n".join(lines) + "\n"


def materialize(work, name, *, trace=TRACE, cpu_sources=None, core_inputs=None):
    cfg = config(name)
    sources = {"Fabric": fabric(cfg)}
    paths = [HERE / f"{n}.xdl" for n in ("BusGrant", "AxiInbox")]
    top = "Fabric"
    if name == "cpu":
        top, sources["CoreFabric"] = harness(cfg, True, trace=trace, core_inputs=core_inputs)
        if cpu_sources is None or "AxiBridge" not in cpu_sources:
            paths.append(EXAMPLES / "axi_lite/AxiBridge.xdl")
        paths.extend(EXAMPLES / "rv32" / f"{n}.xdl" for n in
                     ("Imm32", "RegFile", "Decode32", "Lane32", "Alu32"))
        if cpu_sources is None:
            paths.extend([EXAMPLES / "axi_lite/CoreAxi.xdl", EXAMPLES / "rv32/Core32.xdl"])
        else:
            sources.update(cpu_sources)
    elif name.startswith("banks"):
        top, sources["BankFabric"] = harness(cfg, False)
        paths.extend([HERE / "Bank.xdl", EXAMPLES / "axi_lite" / "AxiDevice.xdl"])
    sources.update({path.stem: path.read_text() for path in paths})
    for stem, text in sources.items():
        (work / f"{stem}.xdl").write_text(text)
    manifest = dict(version=1, top=top, libraries=sorted(set(sources)-{top}),
                    clock="clk", reset="rst", masters=cfg.masters, policy=cfg.policy,
                    windows=[vars(w) for w in cfg.targets])
    (work / "project.json").write_text(json.dumps(manifest, indent=2) + "\n")
    header = ["#ifndef XUMI_MAP_H", "#define XUMI_MAP_H"]
    for w in cfg.targets:
        header.extend([f"#define XUMI_{w.name}_BASE 0x{w.base:08x}u",
                       f"#define XUMI_{w.name}_SIZE {w.size}u"])
    (work / "addresses.h").write_text("\n".join(header + ["#endif", ""]))
    return top


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name", help="single, dual, fixed, moved, cpu, banks1..banks49")
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    config(args.name)
    args.directory.mkdir(parents=True, exist_ok=True)
    if any(args.directory.iterdir()):
        parser.error("generate into an empty directory to avoid stale source files")
    print(materialize(args.directory, args.name))
