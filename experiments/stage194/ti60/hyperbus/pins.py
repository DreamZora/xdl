"""Render only a digital pad boundary for an independently checked U14 board assignment."""
from copy import deepcopy

from experiments.stage194.targets.common import check


def harness(pins, fault):
    # The FPGA and the memory are distinct netlists. Mutate only the FPGA end:
    # using the same wrong permutation on both ends would hide a wiring error.
    fpga = deepcopy(pins)
    if fault == "dq_swap":
        fpga["dq"][0], fpga["dq"][8] = fpga["dq"][8], fpga["dq"][0]
    if fault == "rwds_swap":
        fpga["rwds"].reverse()
    enable = "strobe_enable | !cs_n" if fault == "contention" else "strobe_enable"
    lines = ["""module harness(
    input wire clk, rst, valid, wr,
    input wire [22:0] addr, input wire [31:0] wdata, input wire [3:0] enable,
    output wire ready, done, error, output wire [31:0] rdata,
    output wire ck, ck_n, cs_n, reset_n, dq_oe, rwds_oe,
    inout wire [15:0] dq, inout wire [1:0] rwds
);
    wire [15:0] dq_i, dq_o;
    wire [1:0] rwds_i, rwds_o;
    wire strobe_enable;"""]
    lines.append(f"    assign rwds_oe = {enable};")
    lines.append("    wire unused_leg;")
    ports = []
    for pin in ("ck", "ck_n", "cs_n", "reset_n"):
        ball = "ball_"+fpga[pin]
        lines.append(f"    wire {ball};")
        lines.append(f"    assign {pin} = {ball};")
        target = "unused_leg" if fault == "missing_ck_n" and pin == "ck_n" else ball
        ports.append(f".{pin}({target})")
    for bus in ("dq", "rwds"):
        for i, pin in enumerate(pins[bus]):
            lines.append(f"    tri ball_{pin};")
            lines.append(f"    tran (ball_{pin}, {bus}[{i}]);")
        for i, pin in enumerate(fpga[bus]):
            lines.append(f"    assign ball_{pin} = {bus}_oe ? {bus}_o[{i}] : 1'bz;")
            lines.append(f"    assign {bus}_i[{i}] = ball_{pin};")
    check("pin count", sum(line.startswith(("    tri ball_", "    wire ball_")) for line in lines), 22)
    lines.append("    hyperbus core("+", ".join(ports)+", .rwds_oe(strobe_enable), .*);")
    lines.append("endmodule")
    return "\n".join(lines)+"\n"
