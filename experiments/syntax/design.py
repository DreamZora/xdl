"""Elaborated module, storage and trigger information for every XDL frontend."""

from dataclasses import dataclass, field

from .ir import Expr, Kind, Token


@dataclass(frozen=True)
class Domain:
    clock: str
    edge: str
    reset: str | None
    active_high: bool
    at: Token = field(compare=False)
    async_sync: bool = False


@dataclass(frozen=True)
class LevelSync:
    source: str
    meta: str
    at: Token


@dataclass
class Design:
    name: str
    variant: str = ""
    params: dict[str, int] = field(default_factory=dict)
    locations: dict[str, Token] = field(default_factory=dict)
    inputs: dict[str, Kind] = field(default_factory=dict)
    outputs: dict[str, Kind] = field(default_factory=dict)
    domains: dict[str, Domain] = field(default_factory=dict)
    owners: dict[str, str] = field(default_factory=dict)
    latch: tuple[str, bool] | None = None
    registers: dict[str, Kind] = field(default_factory=dict)
    synchronizers: dict[str, LevelSync] = field(default_factory=dict)
    initial: dict[str, Expr] = field(default_factory=dict)
    wires: dict[str, Expr] = field(default_factory=dict)
    updates: dict[str, Expr] = field(default_factory=dict)
    drives: dict[str, Expr] = field(default_factory=dict)

    @property
    def async_regs(self):
        return set(self.synchronizers) | {s.meta for s in self.synchronizers.values()}

    def sync_level(self, name, source):
        # '$' cannot occur in a user identifier. Only the second stage is visible.
        key = self.owners[name]
        meta = f"xdl${name}$meta"
        at = self.locations[name]
        self.locations[meta] = at
        self.synchronizers[name] = LevelSync(source.text, meta, source)
        for stage, value, site in ((meta, source.text, source), (name, meta, at)):
            self.owners[stage] = key
            self.registers[stage] = "bit"
            self.updates[stage] = Expr("ref", "bit", site, value=value)
            if self.domains[key].reset:
                self.initial[stage] = Expr("const", "bit", at, value=0)

    def rtl(self, *, simulation=False):
        from .systemverilog import emit

        return emit(self, simulation=simulation)
