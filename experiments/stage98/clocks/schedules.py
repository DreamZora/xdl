"""Use the same clock requests in two independent precomputed event models."""
from experiments.stage8c.oracle import Calendar
from experiments.stage8c.simulation import EVENT, FIFO
from experiments.stage8c.structure import require
from experiments.stage94.spec import cdc


def external(design, events):
    # 8c counts falling destination edges. 94 drives rising destination edges.
    if design == EVENT:
        return [(pins | {"clk_dst": 1 - pins["clk_dst"]}, out) for pins, out in events]
    return events


def shared(design):
    schedule = Calendar(design)
    oracle = schedule.oracle
    first_ready = {}
    for step, (inputs, before, after) in enumerate(cdc()):
        params = dict(rst_n=inputs["rst_n"], valid_in=inputs["vi"], ready_out=inputs["ro"])
        if design == FIFO:
            # Hold the same word until accepted, including during stalled writes.
            params["data_in"] = (37 * oracle.pushed + 13) & 255
        schedule.add(clk_src=0, clk_dst=1, **params)
        schedule.add(clk_src=inputs["clk_src"], clk_dst=1 - inputs["clk_dst"])
        if design == EVENT:
            for phase, want, (_, got) in zip(("before", "after"), (before, after), schedule.events[-2:]):
                require(got == {"ready_in": want["ri"], "valid_out": want["vo"]},
                        (step, phase, "94 vs 8c", want, got))
            if after["ri"]:
                first_ready.setdefault(step // 768, step % 768)
    if design == EVENT:
        require(first_ready == {0: 14, 1: 20}, first_ready)
    require(len(schedule.events) == 3072 and not oracle.queued, "incomplete 94 calendar")
    counts = oracle.totals.copy()
    # In 94, the flag vi is high through the stream. Force a stalled request, a
    # pulse during reset release, and an abort of a visible head on both designs.
    schedule.restart()
    schedule.tick(1, 1, 1, 0)
    schedule.restart()
    schedule.repeat(4, 1, 1)
    schedule.repeat(design.depth, 1, 0, 1)
    schedule.repeat(5, 1, 1, 1, 0)
    require(oracle.outputs()["valid_out"], "no blocked head")
    schedule.restart()
    schedule.repeat(5, 1, 1, 0, 1)
    require(not oracle.queued and oracle.totals["cancelled"] >= design.depth, oracle.totals)
    require(oracle.totals["accepted"] == oracle.totals["delivered"] + oracle.totals["cancelled"],
            oracle.totals)
    return external(design, schedule.events), dict(shared=counts, directed=oracle.totals-counts)


def drained(n):
    """Toggle phase n, then reset one endpoint with no new sender input."""
    schedule = Calendar(EVENT)
    schedule.restart()
    schedule.repeat(4, 1, 1)
    for _ in range(n):
        schedule.tick(1, 1, 1, 1)
        schedule.repeat(6, 1, 1, 0, 1)
    require(schedule.oracle.popped == n and schedule.oracle.outputs()["ready_in"], n)
    start = len(schedule.events)
    schedule.add()  # both clocks stopped throughout the local reset pulse
    schedule.repeat(16, 1, 1, 0, 1)
    rows = external(EVENT, schedule.events)
    return [(p | {"local_n": int(i != start)}, q) for i, (p, q) in enumerate(rows)]
