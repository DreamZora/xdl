"""Pre-registered inputs and expected observations. Row numbers start at 1."""


def reservation(**values):
    defaults = dict(rst_n=1, run=1, flush=0, linked=1, authorized=1, book=0, tag=0, arrive=0)
    return defaults | values


RESET = reservation(rst_n=0, run=0, linked=0)
IDLE = reservation()
HOLD = reservation(run=0, arrive=1, book=1, tag=26, linked=0, authorized=0)
A = reservation(book=1, tag=53)
B = reservation(book=1, tag=14)
ATTEND = reservation(arrive=1)
BOTH = reservation(arrive=1, book=1, tag=14)
CLEAR = reservation(flush=1, run=0, linked=0, authorized=0, book=1, arrive=1)
BREAK = reservation(linked=0, authorized=0)

# Columns: input rows, response status, trigger count, first bad row,
# cancelled by flush or reset, of which reset, interrupted by lost premise.
SEAT = {
    "edge": ([RESET, A, HOLD, B, HOLD, ATTEND, CLEAR], "bounded_pass", 1, None, 0, 0, 0),
    "exchange": ([RESET, A, BOTH, IDLE, IDLE], "bounded_pass", 2, None, 0, 0, 0),
    "late": ([RESET, A, HOLD, B, HOLD, IDLE, ATTEND], "failed", 1, 6, 0, 0, 0),
    "assume": ([RESET, A, B, reservation(authorized=0)], "failed", 1, 4, 0, 0, 0),
    "prefix": ([RESET, A, HOLD, B, HOLD], "truncated", 1, 5, 0, 0, 0),
    "quiet": ([RESET, HOLD, IDLE, ATTEND], "untriggered", 0, None, 0, 0, 0),
    "flush": ([RESET, A, B, CLEAR, ATTEND, IDLE], "cancelled", 1, None, 1, 0, 0),
    "reset": ([RESET, A, B, CLEAR | {"rst_n": 0}, ATTEND, IDLE], "cancelled", 1, None, 1, 1, 0),
    "lost": ([RESET, A, B, BREAK, ATTEND, IDLE], "assumption_failed", 1, 4, 0, 0, 1),
    "recover": ([RESET, A, CLEAR, B, IDLE, ATTEND, A, RESET, IDLE],
                "bounded_pass", 3, None, 2, 1, 0),
}
UNKNOWN = [reservation(clk=0), reservation(clk=1)]  # unknown busy before reset

# Each mutation changes a single hardware statement. First failing *assertion*,
# not the first different waveform (the latter may be one row earlier).
FAULTS = {
    "drop_tag": ("take ? tag : owner", "take ? 0 : owner", "edge", "loaded", 4),
    "overwrite": ("take ? tag : owner", "(active & book) ? tag : owner", "edge", "hold", 6),
    "skip_clear": ("flush ? 0 : (take | (busy & !check_in))",
                   "take | (busy & !check_in)", "flush", "cleared", 4),
    "no_check_in": ("drive checked_in = check_in", "drive checked_in = 0",
                    "edge", "response", 6),
}


def seat_trace(rows):
    """A physical slot, independent of the property deadline."""
    slot = None
    for row, v in enumerate(rows, 1):
        def pins():
            present = slot is not None
            live = v["run"] and not v["flush"]
            return dict(accepted=int(live and v["book"] and (not present or v["arrive"])),
                        offered=int(present), checked_in=int(live and present and v["arrive"]),
                        ticket=slot if present else 0)

        before = pins() if row > 1 else None
        if not v["rst_n"] or v["flush"]:
            slot = None
        elif v["run"]:
            if v["arrive"]:
                slot = None
            if slot is None and v["book"]:
                slot = v["tag"]
        yield {"sample": row, "before": before, "after": pins()}


def thermal(symbols):
    # 41 is the first hot code. 'p' and 'q' pause at opposite temperatures.
    symbols = symbols.replace(" ", "")
    for symbol in symbols:
        assert symbol in "rRchbutplqsx"
        yield dict(rst=int(symbol in "rR"), enabled=int(symbol not in "pqsR"),
                   service=int(symbol in "sx"), temperature=41 if symbol in "hbutq" else 40,
                   armed=int(symbol != "u"), breaker=int(symbol in "blpq"))


# A response is the registered contact visible *before* the sampling edge.
# h: hot and armed; b: also close breaker; u: hot unarmed; l: cold and close;
# t: hot with no further action; p/q: paused, cold/hot; x/s: service/on pause.
# Expected alarm rows, then first missed deadline or None. 'r' always first.
THERMAL = {
    "boundary": ("rchplpc", [3], None),
    "expiry": ("rchqctp", [3, 6], 6),
    "on_trigger": ("rlhcc", [3], None),
    "one_later": ("rcbccc", [3], None),
    "too_late": ("rchclc", [3], 5),
    "idle": ("rccpqc", [], None),
    "warm": ("rhhhhh", [], None),
    "unarmed": ("rcuhhh", [], None),
    "pause_low": ("rchbphhc", [3], None),
    "pause_high": ("rcqhcc", [4], 6),
    "short": ("rchc", [3], None),
    "cut": ("rchcshtc", [3], None),
    "service": ("rchcxhcc", [3], None),
    "reset": ("rchcRhcc", [3], None),
    "rearm": ("rchscbchcc", [3, 6, 8], 10),
    "coincide": ("rchlhcc", [3, 5], None),
    "repeat": ("rchchcchcc", [3, 5, 8], 5),
    "late_reset": ("rchccrchcc", [3, 8], 5),
    "split": ("rchscuqchplpc", [3, 9], None),
}
