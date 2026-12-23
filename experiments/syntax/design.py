"""Storage and triggers retained until SystemVerilog emission."""

from dataclasses import dataclass, field

from .names import sv_id
from .values import Token, Wire, width


def decl(name, bits):
    name = sv_id(name)
    return name if bits == 1 else f"[{bits-1}:0] {name}"


@dataclass(frozen=True)
class Domain:
    clock: str
    edge: str
    reset: str
    active_high: bool
    at: Token = field(compare=False)

    def trigger(self, simulation):
        clk = sv_id(self.clock)
        if self.edge == "both":
            if not simulation:
                self.at.error("E_TARGET", "dual-edge state requires a target mapping or --sim-rtl")
            return f"posedge {clk} or negedge {clk}"
        edge = "posedge" if self.edge == "rising" else "negedge"
        return f"{edge} {clk}"


@dataclass
class Design:
    name: str
    variant: str = ""
    inputs: dict[str, int] = field(default_factory=dict)
    outputs: dict[str, int] = field(default_factory=dict)
    domains: dict[str, Domain] = field(default_factory=dict)
    owners: dict[str, str] = field(default_factory=dict)
    latch: tuple[str, bool] | None = None
    initial: dict[str, Wire] = field(default_factory=dict)
    wires: dict[str, Wire] = field(default_factory=dict)
    updates: dict[str, Wire] = field(default_factory=dict)
    drives: dict[str, Wire] = field(default_factory=dict)

    def rtl(self, *, simulation=False):
        ports = [f"input wire {decl(n, w)}" for n, w in self.inputs.items()]
        storage = "reg" if self.latch else "wire"
        ports += [f"output {storage} {decl(n, w)}" for n, w in self.outputs.items()]
        lines = [f"module {sv_id(self.name)}(", "    " + ",\n    ".join(ports), ");"]
        for n, init in self.initial.items():
            lines.append(f"    reg {decl(n, width(init.kind))};")
        for n, wire in self.wires.items():
            lines.append(f"    wire {decl(n, width(wire.kind))} = {wire.sv};")
        if self.latch:
            gate, high = self.latch
            cond = ("" if high else "!") + sv_id(gate)
            lines += ["    always_latch begin", f"        if ({cond}) begin"]
            for n, value in self.drives.items():
                lines.append(f"            {sv_id(n)} <= {value.sv};")
            lines += ["        end", "    end"]
        else:
            for n, value in self.drives.items():
                lines.append(f"    assign {sv_id(n)} = {value.sv};")
        for key, domain in self.domains.items():
            trigger = domain.trigger(simulation)
            names = [n for n in self.initial if self.owners[n] == key]
            if not names:
                continue
            cond = ("" if domain.active_high else "!") + sv_id(domain.reset)
            lines += [f"    always @({trigger}) begin", f"        if ({cond}) begin"]
            for n in names:
                lines.append(f"            {sv_id(n)} <= {self.initial[n].sv};")
            lines.append("        end else begin")
            for n in names:
                lines.append(f"            {sv_id(n)} <= {self.updates[n].sv};")
            lines += ["        end", "    end"]
        return "\n".join([*lines, "endmodule", ""])
