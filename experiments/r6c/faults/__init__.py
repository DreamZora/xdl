"""One replacement per run, exact first differences on the frozen R6c.2 calendar."""
from .. import single

COPY, PLAN = "DmaCopy.xdl", "DmaPlan.xdl"
ROOM = "source_room < dest_room ? source_room : dest_room"
# 1-based global index, first post-edge output in declaration order, expected, observed.
MUTATIONS = {
    "pending_at_reset": (COPY, "reg success: bit = 0", "reg success: bit = 1", 1, "done", 0, 1),
    "busy_restart": (COPY, "start & !active & !success", "start & !success", 4, "error", 0, 1),
    "early_irq": (COPY, "drive irq = success | failed", "drive irq = success | failed | waiting",
                  11, "irq", 0, 1),
    "unacked_restart": (COPY, "!active & !success & !failed", "!active & !failed", 14, "busy", 0, 1),
    "four_beats": (PLAN, "chunk > 16 ? 16 : chunk", "chunk", 26, "arlen", 3, 1),
    "tail_overwrite": (PLAN, "tail == 2 ? 7 : 15", "15", 40, "wstrb", 7, 15),
    "source_page": (PLAN, ROOM, "dest_room", 48, "arlen", 0, 3),
    "data_releases_aw": (COPY, "send_addr & !awready", "send_addr & !wready", 51, "awvalid", 1, 0),
    "dest_page": (PLAN, ROOM, "source_room", 97, "arlen", 1, 3),
    "aw_advances_data": (COPY, "send_data & wready", "send_data & (wready | awready)",
                         101, "wdata", 0xF3AA6118, 0x17CE853C),
    "overlap": (PLAN, "& (dest_end <= LIMIT) & separate", "& (dest_end <= LIMIT)",
                288, "busy", 0, 1),
    "lose_bready": (COPY, "sent | (waiting & !bvalid)", "sent", 638, "busy", 1, 0),
    "stop_on_first_bad": (COPY, "take_r & at_end", "take_r & (at_end | bad_read)", 870, "busy", 1, 0),
    "forget_poison": (COPY, "finish_r & (poisoned | bad_read)", "finish_r & bad_read",
                      873, "busy", 0, 1),
    "miss_last_bad": (COPY, "finish_r & (poisoned | bad_read)", "finish_r & poisoned",
                      933, "busy", 0, 1),
    "swallow_bresp": (COPY, "bid | (bresp != 0)", "bid", 992, "busy", 0, 1),
    "reject_max": (PLAN, "length <= 4096", "length < 4096", 2153, "busy", 1, 0),
    "ignore_rid": (COPY, "rid | (rresp != 0)", "(rresp != 0)", 4733, "busy", 0, 1),
    "ignore_bid": (COPY, "bid | (bresp != 0)", "(bresp != 0)", 4758, "busy", 0, 1),
    "ignore_rlast": (COPY, "(rresp != 0) | (rlast != at_end)", "(rresp != 0)", 4778, "busy", 0, 1),
}
FAULTS = {name: (file, old, changed, (n, "after", pin, expected, actual))
          for name, (file, old, changed, n, pin, expected, actual) in MUTATIONS.items()}

# Distinguish an external missing reset from an incorrect Xumi reset value.
DROPPED_RESET = (1933, "after", "done", 0, 1)


def calendar():
    rows, ranges = [], {}
    for name, group in (single.cases() | single.malformed()).items():
        ranges[name] = [len(rows)+1, len(rows)+len(group)]
        rows.extend(group)
    return rows, ranges


def where(ranges, n):
    for name, (start, end) in ranges.items():
        if start <= n <= end:
            return dict(group=name, local_sample=n-start+1)
    raise ValueError(f"unmapped sample {n}")
