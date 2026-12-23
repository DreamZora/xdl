"""One clock domain, parallel next-state assignments, combinational outputs."""

from dataclasses import dataclass, field

from .values import Wire, width


def decl(name, bits):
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
        lines = [f"module {self.name}(", "    " + ",\n    ".join(ports), ");"]
        for n, init in self.initial.items():
            lines.append(f"    reg {decl(n, width(init.kind))};")
        for n, wire in self.wires.items():
            lines.append(f"    wire {decl(n, width(wire.kind))} = {wire.sv};")
        for n, value in self.drives.items():
            lines.append(f"    assign {n} = {value.sv};")
        if self.initial:
            lines += [f"    always @(posedge {self.clock}) begin",
                      f"        if ({self.reset}) begin"]
            for n, init in self.initial.items():
                lines.append(f"            {n} <= {init.sv};")
            lines.append("        end else begin")
            for n in self.initial:
                lines.append(f"            {n} <= {self.updates[n].sv};")
            lines += ["        end", "    end"]
        return "\n".join([*lines, "endmodule", ""])
