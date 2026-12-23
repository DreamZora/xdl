"""One clock domain, parallel next-state assignments, combinational outputs."""

from dataclasses import dataclass, field

from .names import sv_id
from .values import Wire, width


def decl(name, bits):
    name = sv_id(name)
    return name if bits == 1 else f"[{bits-1}:0] {name}"


@dataclass
class Design:
    name: str
    variant: str = ""
    inputs: dict[str, int] = field(default_factory=dict)
    outputs: dict[str, int] = field(default_factory=dict)
    clock: str = ""
    reset: str = ""
    initial: dict[str, Wire] = field(default_factory=dict)
    wires: dict[str, Wire] = field(default_factory=dict)
    updates: dict[str, Wire] = field(default_factory=dict)
    drives: dict[str, Wire] = field(default_factory=dict)

    def rtl(self):
        ports = [f"input wire {decl(n, w)}" for n, w in self.inputs.items()]
        ports += [f"output wire {decl(n, w)}" for n, w in self.outputs.items()]
        lines = [f"module {sv_id(self.name)}(", "    " + ",\n    ".join(ports), ");"]
        for n, init in self.initial.items():
            lines.append(f"    reg {decl(n, width(init.kind))};")
        for n, wire in self.wires.items():
            lines.append(f"    wire {decl(n, width(wire.kind))} = {wire.sv};")
        for n, value in self.drives.items():
            lines.append(f"    assign {sv_id(n)} = {value.sv};")
        if self.initial:
            lines += [f"    always @(posedge {sv_id(self.clock)}) begin",
                      f"        if ({sv_id(self.reset)}) begin"]
            for n, init in self.initial.items():
                lines.append(f"            {sv_id(n)} <= {init.sv};")
            lines.append("        end else begin")
            for n in self.initial:
                lines.append(f"            {sv_id(n)} <= {self.updates[n].sv};")
            lines += ["        end", "    end"]
        return "\n".join([*lines, "endmodule", ""])
