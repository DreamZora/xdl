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
    reset: str | None
    active_high: bool
    at: Token = field(compare=False)
    async_sync: bool = False

    def trigger(self, simulation):
        clk = sv_id(self.clock)
        if self.edge == "both":
            if not simulation:
                self.at.error("E_TARGET", "dual-edge state requires a target mapping or --sim-rtl")
            return f"posedge {clk} or negedge {clk}"
        edge = "posedge" if self.edge == "rising" else "negedge"
        return f"{edge} {clk}"

    def release_chain(self, key, trigger):
        """One asynchronous assertion and two release stages per destination."""
        raw = sv_id(self.reset)
        edge = "posedge" if self.active_high else "negedge"
        active = raw if self.active_high else f"!{raw}"
        stages = f"xdl${key}$release"
        local = f"xdl${key}$reset"
        return local, [
            f'    (* ASYNC_REG = "TRUE" *) reg [1:0] {stages};',
            f"    always @({trigger} or {edge} {raw}) begin",
            f"        if ({active}) {stages} <= 2'b11;",
            f"        else {stages} <= {{{stages}[0], 1'b0}};",
            "    end",
            f"    wire {local} = {stages}[1];",
        ]


@dataclass
class Design:
    name: str
    variant: str = ""
    inputs: dict[str, int] = field(default_factory=dict)
    outputs: dict[str, int] = field(default_factory=dict)
    domains: dict[str, Domain] = field(default_factory=dict)
    owners: dict[str, str] = field(default_factory=dict)
    latch: tuple[str, bool] | None = None
    registers: dict[str, str | int] = field(default_factory=dict)
    async_regs: set[str] = field(default_factory=set)
    initial: dict[str, Wire] = field(default_factory=dict)
    wires: dict[str, Wire] = field(default_factory=dict)
    updates: dict[str, Wire] = field(default_factory=dict)
    drives: dict[str, Wire] = field(default_factory=dict)

    def sync_level(self, name, source):
        # '$' cannot occur in a user identifier. Only the second stage is visible.
        key = self.owners[name]
        meta = f"xdl${name}$meta"
        for stage, value in ((meta, source), (name, meta)):
            self.owners[stage] = key
            self.registers[stage] = "bit"
            self.async_regs.add(stage)
            self.updates[stage] = Wire("bit", sv_id(value))
            if self.domains[key].reset:
                self.initial[stage] = Wire("bit", "1'd0")

    def rtl(self, *, simulation=False):
        ports = [f"input wire {decl(n, w)}" for n, w in self.inputs.items()]
        storage = "reg" if self.latch else "wire"
        ports += [f"output {storage} {decl(n, w)}" for n, w in self.outputs.items()]
        lines = [f"module {sv_id(self.name)}(", "    " + ",\n    ".join(ports), ");"]
        for n, kind in self.registers.items():
            attr = '(* ASYNC_REG = "TRUE" *) ' if n in self.async_regs else ""
            lines.append(f"    {attr}reg {decl(n, width(kind))};")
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
            names = [n for n in self.registers if self.owners[n] == key]
            if not names:
                continue
            if domain.async_sync:
                cond, release = domain.release_chain(key, trigger)
                lines.extend(release)
                trigger += f" or posedge {cond}"
            elif domain.reset:
                cond = ("" if domain.active_high else "!") + sv_id(domain.reset)
            lines.append(f"    always @({trigger}) begin")
            if domain.reset:
                lines.append(f"        if ({cond}) begin")
                for n in names:
                    lines.append(f"            {sv_id(n)} <= {self.initial[n].sv};")
                lines.append("        end else begin")
            indent = "            " if domain.reset else "        "
            for n in names:
                lines.append(f"{indent}{sv_id(n)} <= {self.updates[n].sv};")
            if domain.reset:
                lines.append("        end")
            lines.append("    end")
        return "\n".join([*lines, "endmodule", ""])
