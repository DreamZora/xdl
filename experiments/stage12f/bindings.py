"""Engineering policies. No mutation names, fault schedules or DUT model here."""

from xumi_tools.observe import Completion, Drain, Stream, points


def batches(actual, reference):
    stream = Stream("valid_out", "ready_out", ("word_out",))
    done = Completion("done", "pulse")
    drain = Drain(2)
    resets = accepted = stalled_last = inactive = 0
    for p in points(actual, reference, reset="rst"):
        inputs, pins = p.inputs, p.observed
        give = stream.step(p)
        p.match("capacity", ("ready_in", "part_ready"))
        p.match("fragment", ("part_tag", "part_byte", "part_last"),
                valid="part_valid", inactive="zero")
        inactive += 1 - p.match("saved", ("partial",), valid="half", inactive="zero")
        p.match("word", ("word_out",), valid="valid_out", inactive="zero")
        tail = (pins["word_out"] >> 17) & 1
        done.step(p, give & tail)
        if p.phase == "after":
            if p.reset:
                resets += 1
                drain.cancel()
            else:
                drain.step(p.sample, credit=credit, debit=release,
                           premise=inputs["permit"] & inputs["ready_out"])
        elif not p.reset:
            take = inputs["valid_in"] & pins["ready_in"]
            accepted += take
            stalled_last += int(tail and pins["valid_out"] and not inputs["ready_out"])
            credit = take * (1 if inputs["word_in"] & (1 << 16) else 2)
            release = pins["part_valid"] & pins["part_ready"]
    return dict(accepted=accepted, delivered=stream.delivered, stalls=stream.stalls,
                stalled_last=stalled_last, held_cancelled=stream.cancelled_holds,
                resets=resets, completions=done.triggers, half_inactive=inactive,
                bytes=drain.report())


def writeback(actual, reference, *, tiles=False):
    payload = ("out_addr", "out_sum", "out_value", "last")
    stream = Stream("valid_out", "ready_out", payload)
    done = Completion("finished", "sticky")
    drain = Drain(16)
    resets = accepted = stalled_last = 0
    for p in points(actual, reference, reset="rst"):
        inputs, pins = p.inputs, p.observed
        give = stream.step(p)
        p.match("capacity", ("ready_in",))
        p.match("write", payload, valid="valid_out", inactive="zero")
        p.match("publish", ("tag",), valid="publish", inactive="ignore")
        if tiles:
            p.match("operand", ("a_tile", "b_tile"), valid="launch", inactive="zero")
        done.step(p, give & pins["last"])
        if p.phase == "after":
            if p.reset:
                resets += 1
                drain.cancel()
            else:
                drain.step(p.sample, credit=credit, debit=debit, premise=inputs["ready_out"])
        elif not p.reset:
            accepted += inputs["valid_in"] & pins["ready_in"]
            stalled_last += int(pins["last"] and pins["valid_out"] and not inputs["ready_out"])
            # N3 publishes on the last of seven products. Exclude padded rows and columns.
            tile = pins["tag"] // 7
            words = (3 if tile >= 16 else 4) * (1 if tile & 1 else 4)
            credit, debit = words * pins["publish"], give
    return dict(accepted=accepted, delivered=stream.delivered, stalls=stream.stalls,
                stalled_last=stalled_last, held_cancelled=stream.cancelled_holds,
                resets=resets, completions=done.triggers, words=drain.report())


def ram(actual, reference):
    counts = dict(known=0, partial=0, unknown=0)
    for p in points(actual, reference, reset="rst"):
        p.known("q", 8)
        mask = p.observed["q"]["known"]
        counts["known" if mask == 255 else "unknown" if mask == 0 else "partial"] += 1
    return counts


def irq(actual, reference):
    request = Stream("req_valid", "req_ready", ("fetch", "addr", "write_en", "size_code",
                                                "strb", "wdata"), reset_valid=1)
    interrupts = exceptions = cancelled = 0
    entering = False
    for p in points(actual, reference, reset="rst"):
        request.step(p)
        trap = p.match("trap", ("interrupt", "pc", "insn"), valid="trap", inactive="ignore")
        if trap:
            p.expect("exclusive", "retire", 0)
        if p.phase == "before":
            entering = trap and not p.reset
            cancelled += trap and p.reset
            if entering:
                interrupts += p.observed["interrupt"]
                exceptions += 1 - p.observed["interrupt"]
        elif entering:
            p.match("saved", ("mepc", "mcause", "mtval"))
    return dict(stalls=request.stalls, irq=interrupts, exceptions=exceptions, cancelled=cancelled)
