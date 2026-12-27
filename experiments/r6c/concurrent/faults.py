"""Counterexamples for independent auditing and for real source mutations."""
from copy import deepcopy

from . import Origin
from .audit import audit
from .jobs import BASE, IMAGE, word


# These first differences refer to the frozen sample numbering, starting at 1.
SOFTWARE = {
    "slots_swapped": ("w0 ? word1 : word0", "w0 ? word0 : word1",
                      (16, "after", "wdata", 0x8845B497, 0xE9571710)),
    "first_b_finishes": ("writing & (reply0 | accept0) & (!pair | reply1 | accept1)",
                         "writing & (accept0 | accept1)", (27, "after", "busy", 1, 0)),
    "forget_error": ("let problem = fault | bad_r | bad_b", "let problem = bad_r | bad_b",
                     (235, "after", "busy", 0, 1)),
}


def negative(rows, ids, origins):
    """Inject malformed or misattributed responses without changing the DUT."""
    failures = {}

    def probe(name, n, key, change, *, history=False, invisible=False):
        trace, tags = deepcopy(rows), list(origins)
        change(trace, tags)
        if invisible:
            # An equal-code B from another transaction cannot be distinguished
            # without target metadata. Require the pin-only check to pass.
            audit(trace, ids)
        try:
            audit(trace, ids, tags if history else None)
        except ValueError as exc:
            if not str(exc).startswith(f"sample {n} {key}:"):
                raise
            failures[name] = dict(sample=n, key=key, detail=str(exc),
                                  target_history=history, invisible_to_pin_checks=invisible)
            return
        raise ValueError(f"{name}: missed fault")

    def exchange(trace, channel, a, b):
        x, y = trace[a-1][0], trace[b-1][0]
        x[channel], y[channel] = y[channel], x[channel]

    if ids == 1:
        def swap_words(trace, tags):
            for a, b in zip((7, 9, 10, 11), (12, 14, 15, 16)):
                exchange(trace, "rdata", a, b)

        def swap_owners(trace, tags):
            tags[26], tags[27] = tags[27], tags[26]

        probe("same_id_reads", 7, "rdata", swap_words)
        probe("same_id_writes", 27, "b_owner", swap_owners, history=True, invisible=True)
    else:
        probe("cross_read", 7, "rdata", lambda t, _: exchange(t, "rid", 7, 9))
        probe("cross_write", 27, "b_owner", lambda t, _: exchange(t, "bid", 27, 28),
              history=True, invisible=True)

    def stale_b(trace, tags):
        tags[712] = Origin("cancel_b", tags[712].burst, 0)

    # First still-undelivered beat of that ID from the cancelled command.
    stale = word(IMAGE, BASE+0x700+(8 if ids == 1 else 20))
    probe("stale_read", 481, "rdata", lambda t, _: t[480][0].update(rdata=stale))
    probe("stale_write", 713, "b_owner", stale_b, history=True, invisible=True)
    probe("orphan_after_reset", 687, "bid", lambda t, _: t[686][0].update(bvalid=1))
    probe("early_irq", 27, "irq", lambda t, _: t[26][1].update(irq=1))
    probe("false_success", 235, "done", lambda t, _: t[234][1].update(done=1, error=0))
    probe("early_last", 7, "rlast", lambda t, _: t[6][0].update(rlast=1))
    probe("wrong_word", 17, "wdata", lambda t, _: t[16][2].update(wdata=t[21][2]["wdata"]))
    return failures
