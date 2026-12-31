"""Elaborated module, storage and trigger information for every Xumi frontend."""

from dataclasses import dataclass, field
from itertools import chain

from .channels import Channel
from .constraints import Constraint
from .ir import Expr, Kind, Token, nodes
from .memory import Ram


@dataclass(frozen=True)
class Domain:
    clock: str
    edge: str
    reset: str | None
    active_high: bool
    at: Token = field(compare=False)
    async_sync: bool = False


@dataclass(frozen=True)
class Latch:
    gate: str
    high: bool
    at: Token = field(compare=False)


@dataclass(frozen=True)
class LevelSync:
    source: str
    meta: str
    at: Token


@dataclass(frozen=True)
class Port:
    name: str
    kind: Kind
    domain: str | None
    at: Token


@dataclass(frozen=True)
class Signature:
    """The checked interface of one specialization, independent of its users."""

    name: str
    params: tuple[tuple[str, int], ...]
    constraints: tuple[Constraint, ...]
    inputs: tuple[Port, ...]
    outputs: tuple[Port, ...]
    domains: tuple[tuple[str, Domain], ...]
    latch: Latch | None

    @property
    def symbol(self):
        # '$' separates fields and cannot appear in a Xumi identifier.
        return self.name + "".join(f"${key}${value}" for key, value in self.params)


@dataclass(frozen=True)
class Instance:
    signature: Signature
    at: Token
    controls: dict[str, str]
    inputs: dict[str, Expr]


@dataclass
class Design:
    name: str
    at: Token
    variant: str = ""
    params: dict[str, int] = field(default_factory=dict)
    constraints: tuple[Constraint, ...] = ()
    locations: dict[str, Token] = field(default_factory=dict)
    inputs: dict[str, Kind] = field(default_factory=dict)
    outputs: dict[str, Kind] = field(default_factory=dict)
    domains: dict[str, Domain] = field(default_factory=dict)
    owners: dict[str, str] = field(default_factory=dict)
    latch: Latch | None = None
    registers: dict[str, Kind] = field(default_factory=dict)
    channels: dict[str, Channel] = field(default_factory=dict)
    memories: dict[str, Ram] = field(default_factory=dict)
    instances: dict[str, Instance] = field(default_factory=dict)
    synchronizers: dict[str, LevelSync] = field(default_factory=dict)
    initial: dict[str, Expr] = field(default_factory=dict)
    wires: dict[str, Expr] = field(default_factory=dict)
    updates: dict[str, Expr] = field(default_factory=dict)
    drives: dict[str, Expr] = field(default_factory=dict)

    def signature(self):
        def ports(kinds):
            return tuple(Port(n, k, self.owners.get(n), self.locations[n]) for n, k in kinds.items())

        return Signature(self.name, tuple(self.params.items()), self.constraints,
                         ports(self.inputs), ports(self.outputs), tuple(self.domains.items()), self.latch)

    def nodes(self):
        arguments = (arg for inst in self.instances.values() for arg in inst.inputs.values())
        ports = (arg for ram in self.memories.values() for arg in ram.operands())
        endpoints = (arg for ch in self.channels.values() for arg in ch.operands())
        return nodes(chain(arguments, ports, endpoints, self.wires.values(), self.initial.values(),
                           self.updates.values(), self.drives.values()))

    @property
    def async_regs(self):
        return set(self.synchronizers) | {s.meta for s in self.synchronizers.values()}

    def sync_level(self, name, source):
        # '$' cannot occur in a user identifier. Only the second stage is visible.
        key = self.owners[name]
        meta = f"xumi${name}$meta"
        at = self.locations[name]
        self.locations[meta] = at
        self.synchronizers[name] = LevelSync(source.text, meta, source)
        for stage, value, site in ((meta, source.text, source), (name, meta, at)):
            self.owners[stage] = key
            self.registers[stage] = "bit"
            self.updates[stage] = Expr("ref", "bit", site, value=value)
            if self.domains[key].reset:
                self.initial[stage] = Expr("const", "bit", at, value=0)

    def rtl(self, *, simulation=False, target="sv", source=None, comments=True):
        from .outputs import emit

        return emit(self, simulation=simulation, target=target, source=source, comments=comments)
