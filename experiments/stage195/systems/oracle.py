"""External event journals. No synthesis, Xumi simulation or device data needed."""
from itertools import product

from experiments.stage175.native.verify import require


def schedule():
    # Reset, offer twice, then attempt a normal request while blocked.
    probe = [(1, 1, 1, 1), (0, 1, 1, 0), (0, 1, 1, 0), (0, 1, 0, 0),
             (0, 1, 0, 1), (0, 0, 1, 1)]
    yield from probe
    yield (0, 1, 1, 1)
    yield (0, 1, 1, 1)
    yield (1, 1, 1, 1)  # Cancel pending work even though go=1.
    # Cover every adjacent pair, including gaps and changing rejected offers.
    for pair in product(product(range(2), repeat=3), repeat=2):
        for request in pair:
            yield (0, *request)
    # Fill the entire history with a nonuniform sequence then drain.
    for i in range(40):
        yield (0, 1, int(i % 7 in (0, 1, 4)), 1)
    yield from probe
    yield from [(0, 0, 1, 1)] * 4


def journal(top, width):
    pending = []
    accepted = []
    receipts = []
    mask = (1 << width) - 1
    events = []
    for cycle, pins in enumerate(schedule(), 1):
        rst, valid, data, go = pins

        def observe():
            ready = int(not pending or go)
            tag = accepted[-1] if accepted else 0
            if top == "toll":
                total = sum(receipts) & mask
            else:
                total = sum(value << i for i, value in enumerate(reversed(accepted[-width:])))
            return [ready, int(bool(pending)), tag, total]

        before = observe() if cycle > 1 else None
        effect = {}
        if rst:
            accepted.clear()
            pending.clear()
            receipts.clear()
        else:
            if pending and go:
                event = pending.pop()
                if top == "toll":
                    receipts.append(1 + event)
                    effect["charged"] = receipts[-1]
                else:
                    effect["acknowledged"] = event
            if valid and not pending:
                accepted.append(data)
                effect["received"] = data
                if top == "toll":
                    pending.append(data)
                elif accepted[-2:] == [1, 1]:
                    pending.append(cycle)
                    effect["raised"] = cycle
        events.append(dict(cycle=cycle, pins=pins, before=before, after=observe(), effect=effect))

    final = 3 if top == "toll" else 6 & mask
    require(events[3]["effect"] == {} and events[5]["after"] == [1, 0, 0, final], events[:6])
    require(events[-1]["after"] == [1, 0, 0, final], events[-1])
    require(any(e["after"][-1] >> (width - 1) for e in events), "MSB never high")
    if top == "toll":
        require(events[4]["effect"] == {"charged": 2, "received": 0}, events[4])
    else:
        require(events[4]["effect"] == {"acknowledged": 3, "received": 0}, events[4])
    return events


def totals(events):
    return dict(cycles=len(events), observations=2 * len(events) - 1,
                last_effect=next(e for e in reversed(events) if e["effect"]),
                final=events[-1]["after"])


def bench(top, events):
    """Explicit two-bit tests for Icarus, checking all decoded pins twice per cycle."""
    def bits(values):
        return "".join(map(str, values))

    def expected(values):
        if values is None:
            return "xxxxx"
        return bits(values[:3]) + f"{values[-1]:02b}"

    calls = []
    for event in events:
        calls.append(f"        tick(4'b{bits(event['pins'])}, "
                     f"5'b{expected(event['before'])}, 5'b{expected(event['after'])});")
    return f"""`timescale 1ns/1ps
module bench;
    integer cycle;
    reg clk, rst, valid, data, go;
    wire ready, pending, tag;
    wire [1:0] total;
    {top} dut(.clk(clk), .rst(rst), .valid(valid), .data(data), .go(go),
              .ready(ready), .pending(pending), .tag(tag), .total(total));
    task check;
        input [4:0] want;
        begin
            if ({{ready, pending, tag, total}} !== want)
                $fatal(1, "cycle=%0d clk=%b want=%b got=%b",
                       cycle, clk, want, {{ready, pending, tag, total}});
        end
    endtask
    task tick;
        input [3:0] pins;
        input [4:0] pre, post;
        begin
            cycle = cycle + 1;
            {{rst, valid, data, go}} = pins;
            #25;
            if (cycle > 1)
                check(pre);
            #25 clk = 1;
            #25 check(post);
            #25 clk = 0;
        end
    endtask
    initial begin
        clk = 0;
        cycle = 0;
        #100;
{chr(10).join(calls)}
        $display("PASS cycles=%0d total=%0d", cycle, total);
        $finish(0);
    end
endmodule
"""
