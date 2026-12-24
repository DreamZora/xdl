"""Score transfers on independent source/destination edges, without peeking at DUT state."""

from collections import Counter
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from .frontend import compile_source
from .verify_rtl import ROOT, run


def testbench(module, width, depth):
    # The event bridge carries no payload. Its independent queue has one slot.
    event = module == "EventBridge"
    return f"""
module tb;
    localparam W = {width}, D = {depth};
    logic clk_src = 0, clk_dst = 1, rst_n = 1;
    logic valid_in = 0, ready_out = 0;
    wire ready_in, valid_out;
    logic [W-1:0] data_in;
    wire [W-1:0] data_out;
    {"assign data_out = '0;" if event else ""}
    {module} dut(.*);
""" + """
    // Model only accepted items. Clock ratio and synchronization delay never
    // enter the ordering oracle. Sequence numbers restart at a shared reset.
    logic [W-1:0] expected [0:D-1];
    integer sent, received, goal, src_edges, dst_edges, epoch = 0;
    logic stalled;

    task observe;
        if ((^{ready_in, valid_out, data_out}) === 1'bx)
            $fatal(1, "t=%0t unknown pins ready=%b valid=%b data=%h",
                   $time, ready_in, valid_out, data_out);
        if ((src_edges < 2 || dst_edges < 2) && (ready_in || valid_out))
            $fatal(1, "t=%0t transfer enabled before reset release", $time);
        if (sent - received == D && ready_in)
            $fatal(1, "t=%0t ready while full at item %0d", $time, sent);
        if (stalled && !valid_out)
            $fatal(1, "t=%0t withdrew blocked item %0d", $time, received);
        if (valid_out && received >= sent)
            $fatal(1, "t=%0t duplicate or unsolicited item %0d", $time, received);
        if (valid_out && data_out !== expected[received % D])
            $fatal(1, "t=%0t item %0d: data=%h expected=%h", $time, received,
                   data_out, expected[received % D]);
        if (!valid_out && data_out !== 0)
            $fatal(1, "t=%0t nonzero invalid payload %h", $time, data_out);
    endtask

    task tick(input logic src, dst);
        logic push, pop;
        logic previous_ready, previous_valid;
        valid_in = sent < goal;
        // Hold the same offer through backpressure and vary bits beyond bit 8.
        data_in = (sent + 1) * 32'h9e3779b9 ^ (sent >> 3) ^ epoch;
        #1; observe();
        push = src && valid_in && ready_in;
        pop = dst && valid_out && ready_out;
        previous_ready = ready_in;
        previous_valid = valid_out;
        stalled = valid_out && !pop;
        // Sample both handshakes before either clock changes.
        {clk_src, clk_dst} = {src, !dst};
        if (push) begin
            expected[sent % D] = """ + ("'0" if event else "data_in") + """;
            sent = sent + 1;
        end
        if (pop) received = received + 1;
        if (src) src_edges = src_edges + 1;
        if (dst) dst_edges = dst_edges + 1;
        #1; observe();
        if ((!src && ready_in != previous_ready) || (!dst && valid_out != previous_valid))
            $fatal(1, "t=%0t peer edge changed a stopped domain", $time);
        stalled = valid_out;
        previous_ready = ready_in;
        previous_valid = valid_out;
        {clk_src, clk_dst} = 2'b01;
        #1; observe();
        if (ready_in != previous_ready || valid_out != previous_valid)
            $fatal(1, "t=%0t status changed on an inactive edge", $time);
    endtask

    task restart;
        // Stop both clocks. Reset must flush outstanding transfers immediately.
        #1; rst_n = 0;
        sent = 0; received = 0; goal = 0; epoch = epoch + 1;
        src_edges = 0; dst_edges = 0; stalled = 0;
        #1; observe();
        valid_in = 0; ready_out = 0;
        rst_n = 1; #1; observe();
    endtask

    task stream(input integer src_period, dst_period, phase);
        integer t;
        goal = sent + 64 * D;
        for (t = 0; t < 50000 && received < goal; t = t + 1) begin
            ready_out = (t % 37) < 19;
            tick(t % src_period == 0, t % dst_period == phase);
        end
        if (received != goal)
            $fatal(1, "timeout periods %0d/%0d phase %0d: sent %0d received %0d goal %0d",
                   src_period, dst_period, phase, sent, received, goal);
        ready_out = 1;
        repeat (24) tick(1, 1);
    endtask

    initial begin
        restart();
        tick(1, 0);
        restart(); // interrupt release
        goal = 1;
        repeat (8) tick(1, 0); // no traffic until both domains have released
        if (sent != 0) $fatal(1, "offered item entered before peer startup");
        restart();
        repeat (16) tick(1, 1);
        goal = D;
        repeat (16) tick(1, 0); // fill with the destination stopped
        tick(0, 1);
        if (valid_out) $fatal(1, "request escaped first stage");
        tick(0, 1);
        if (!valid_out) $fatal(1, "request missing after two stages");
        ready_out = 1;
        tick(0, 1);
        tick(1, 0);
        if (ready_in) $fatal(1, "acknowledgment escaped first stage");
        tick(1, 0);
        if (!ready_in) $fatal(1, "acknowledgment missing after two stages");
        restart();
        repeat (16) tick(1, 1);
        goal = D;
        repeat (32) tick(1, 0); // destination stopped
        if (sent != D) $fatal(1, "capacity %0d expected %0d", sent, D);
        goal = D + 1;
        repeat (32) tick(1, 1); // keep offering against a stalled output
        if (sent != D || !valid_out) $fatal(1, "full stall failed");
        restart(); // discard every in-flight item, including a visible head
        ready_out = 1;
        repeat (24) tick(0, 1);
        repeat (16) tick(1, 1);
        ready_out = 0; goal = D;
        repeat (32) tick(1, 1);
        if (sent != D || !valid_out) $fatal(1, "refill after reset failed");
        ready_out = 1;
        repeat (32) tick(0, 1); // source stopped
        if (received != D) $fatal(1, "drained %0d expected %0d", received, D);
        stream(2, 5, 0); // fast source, periodic simultaneous edges
        stream(5, 2, 1); // fast destination
        stream(5, 7, 0); // relatively prime clock periods
        stream(4, 6, 1); // no simultaneous edges
        $display("PASS");
        $finish;
    end
endmodule
"""


def verify(work, module, width, depth, rtl):
    (work / "dut.sv").write_text(rtl)
    (work / "tb.sv").write_text(testbench(module, width, depth))
    run(work, "iverilog", "-g2012", "-s", "tb", "-o", "sim", "dut.sv", "tb.sv")
    if "PASS" not in run(work, "vvp", "sim").splitlines():
        raise RuntimeError("channel testbench did not finish")
    run(work, "yosys", "-q", "-p",
        f"read_verilog -sv dut.sv; hierarchy -check -top {module}; flatten; proc; opt; "
        "memory_collect; check -assert; write_json before.json; "
        f"synth -top {module} -noabc; check -assert; write_json after.json")

    def netlist(file):
        return json.loads((work / file).read_text())["modules"][module]["cells"].values()

    fields = ("SIZE", "WIDTH", "RD_PORTS", "WR_PORTS", "RD_CLK_ENABLE", "WR_CLK_ENABLE")
    shapes = [tuple(int(c["parameters"][key], 2) for key in fields)
              for c in netlist("before.json") if c["type"] == "$mem_v2"]
    expected = [] if module == "EventBridge" else [(depth, width, 1, 1, 0, 1)]
    if shapes != expected:
        raise RuntimeError(f"expected memory {expected}, got {shapes}")
    memories = len(shapes)
    cells = Counter(cell["type"] for cell in netlist("after.json"))
    flops = sum(v for k, v in cells.items() if "DFF" in k)
    return f"memories={memories}, cells={sum(cells.values())}, DFFs={flops}"


def main():
    examples = ROOT / "examples/storage"
    jobs = [("event", "EventBridge", 1, 1)]
    jobs.extend(("async_fifo", "AsyncFifo", w, d) for d in (2, 4, 8) for w in (1, 8, 17))
    with TemporaryDirectory() as tmp:
        for name, module, width, depth in jobs:
            label = f"{module} W={width} D={depth}" if name != "event" else module
            params = {"W": width, "D": depth} if name != "event" else {}
            source = (examples / f"{name}.xdl").read_text()
            try:
                rtl = compile_source(source, params).rtl()
                result = verify(Path(tmp), module, width, depth, rtl)
            except (RuntimeError, ValueError) as exc:
                raise SystemExit(f"{label}: {exc}") from exc
            print(f"{label}: simulation and synthesis passed, {result}")


if __name__ == "__main__":
    main()
