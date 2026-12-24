"""One read port and one synchronous write port in a single clock domain."""

from dataclasses import dataclass

from .ir import Expr, Token


@dataclass(frozen=True)
class ReadPort:
    name: str
    at: Token
    mode: str
    address: Expr
    enable: Expr | None


@dataclass(frozen=True)
class WritePort:
    at: Token
    address: Expr
    data: Expr
    enable: Expr
    mask: Expr | None


@dataclass
class Ram:
    at: Token
    width: int
    depth: int
    domain: str
    read: ReadPort | None = None
    write: WritePort | None = None

    @property
    def address_width(self):
        return max(1, (self.depth - 1).bit_length())

    def operands(self):
        r, w = self.read, self.write
        return (arg for arg in (r.address, r.enable, w.address, w.data, w.enable, w.mask)
                if arg is not None)


def declarations(p):
    while p.eat("ram"):
        at = p.here
        if p.domain is None or p.design.domains[p.domain].edge == "both":
            at.error("E_RAM", "RAM requires a single active edge")
        name = p.name(declare=True)
        p.need(":")
        width = p.kind()
        p.need("depth")
        depth = p.constant()
        if width == "bit" or depth < 1:
            at.error("E_RAM", "expected uint words and positive depth")
        p.design.memories[name] = Ram(at, width, depth, p.domain)
        p.design.owners[name] = p.domain


def memory(p):
    at = p.here
    name = p.name()
    if name not in p.design.memories:
        at.error("E_RAM", "expected a declared RAM")
    p.check_owner(at, name)
    return p.design.memories[name]


def read_port(p):
    name = p.name(declare=True)
    p.need("=")
    at = p.here
    if at.text not in ("read_old", "read_new", "read_now"):
        at.error("E_RAM", "expected read_old, read_new or read_now")
    p.index += 1
    p.need("(")
    ram = memory(p)
    if ram.read:
        at.error("E_RAM", "duplicate read port")
    p.need(",")
    address = p.typed(ram.address_width)
    enable = None
    if at.text != "read_now":
        p.need(",")
        enable = p.typed("bit")
    p.need(")")
    ram.read = ReadPort(name, at, at.text, address, enable)
    p.readable[name] = ram.width
    p.design.owners[name] = p.domain


def writes(p):
    while p.eat("write"):
        at = p.here
        ram = memory(p)
        if ram.write:
            at.error("E_RAM", "duplicate write port")
        p.need("(")
        address = p.typed(ram.address_width)
        p.need(",")
        data = p.typed(ram.width)
        p.need(",")
        enable = p.typed("bit")
        mask = p.typed(ram.width) if p.eat(",") else None
        p.need(")")
        ram.write = WritePort(at, address, data, enable, mask)
    for ram in p.design.memories.values():
        if ram.domain == p.domain and not (ram.read and ram.write):
            ram.at.error("E_RAM", "expected one read port and one write port")
