"""Sealed stimuli and independent models. No compiler or checker imports."""

# R and C assert both handshakes as well as reset / independent cancellation.
# An integer reserves, (n,) also reclaims, '-' only reclaims and '.' stalls.
RESERVATIONS = {
    "quiet": "R..--.",
    "no_consumer": ["R", 13, 34, 55, ".", 89],
    "one_waiting": ["R", 0, 255, "-"],
    "two_returns": ["R", 197, 83, "-", "-", ".", "-"],
    "equal": ["R", 0, 0, (0,), (255,), "-", "-"],
    "turnover": ["R", 1, (3,), (7,), (15,), "-"],
    "backpressure": ["R", 5, 17, 32, 32, (32,), "-", "-", "."],
    "full_speed": ["R", 3, 0, (143,), (255,), (17,), "-", "-"],
    "cancel_both": ["R", 83, 211, "C", "-", "."],
    "purged": ["R", 7, 9, "C", 84, ".", "-", "-"],
    "reset": ["R", 14, 15, "R", "-", 254, (255,), "-"],
    "already_paid": ["R", 60, "-", 61, "C", "-", 62, "R"],
    "accept_on_empty": ["R", (0,), "-", "-", (128,), "-"],
}

# Each mutation changes only one statement of lease.xdl.
FAULTS = {
    "repeated_head": ("(pop & full) ? tail : head", "head"),
    "skip_head": ("live ? head : 0", "full ? tail : live ? head : 0"),
    "phantom": ("drive offered = live", "drive offered = live | reserve"),
    "lost_second": ("push == pop ? used", "(push & live) | (push == pop) ? used"),
    "stale_count": ("next used = cancel ? 0", "next used = cancel ? used"),
}


def reservation(sequence, fault=""):
    """Model capacity with a list. Return both pins and private occupancy."""
    slots = []

    def observe():
        live = bool(slots)
        full = len(slots) == 2
        value = slots[-1] if full and fault == "skip_head" else slots[0] if live else 0
        return dict(space=int(not full or take), returned=value,
                    offered=int(live or (fault == "phantom" and request)))

    for event in sequence:
        clear = event in ("R", "C")
        pair = isinstance(event, tuple)
        take = clear or event == "-" or pair
        request = clear or isinstance(event, int) or pair
        number = event[0] if pair else event if isinstance(event, int) else 218
        pins = dict(rst=int(event == "R"), cancel=int(event == "C"),
                    reserve=int(request), number=number, reclaim=int(take))
        before, prior = observe(), len(slots)
        if clear:
            preserve = event == "C" and fault == "stale_count"
            slots = [0] * prior if preserve else []
        else:
            if slots and take:
                if fault == "repeated_head" and prior == 2:
                    slots[1] = slots[0]
                slots.pop(0)
            if request and before["space"]:
                if not (fault == "lost_second" and prior and not take):
                    slots.append(number)
        yield pins, before, observe(), prior, len(slots)


# Each pair is (submission, printed copy); "-" absent, "!" blocked/retried.
# Reset/purge also assert both transfers. Number 0 is a real ID.
PRINTS = {
    "idle": ["R", ("!5", "-"), ("-", "!8")],
    "empty": ["R", ("-", 32), (2, 2)],
    "bypass": ["R", (5, 5)],
    "duplicate": ["R", (0, "-"), ("-", 0), ("-", 0)],
    "identical": ["R", (63, "-"), (63, "-"), ("-", 63), ("-", 63)],
    "swap": ["R", (8, "-"), (1, "-"), ("-", 1), ("-", 8)],
    "retry": ["R", (12, "-"), ("!13", "!12"), (14, "!1"), ("-", 12), ("-", 14)],
    "drain": ["R", (1, "-"), (3, "-"), (2, 1), (0, 3), ("-", 2), ("-", 0)],
    "part": ["R", (8, "-"), (9, "-"), (3, 8)],
    "reset": ["R", (35, "-"), (14, "-"), "R", ("-", "!9")],
    "purge": ["R", (10, "-"), (8, "-"), "P", ("!1", "-")],
    "generation": ["R", (36, "-"), "P", (36, "-"), (5, 4), ("-", 37)],
    "stale": ["R", (1, "-"), "P", (1, "-"), ("-", 1)],
    "restart": ["R", "P", (9, "-"), "R", (9, "-"), ("-", 9)],
    "turnover_error": ["R", (23, "-"), (25, 23), (27, 26), ("-", 25)],
    "late_purge": ["R", (23, "-"), (25, 23), (27, "-"), "P", ("-", 25)],
    "long": ["R", (0, "-"), (1, "-"), (2, "-"), (3, "-"), (4, "-"),
             ("-", 0), ("-", 1), ("-", 2), ("-", 3), ("-", 4)],
    "closed": ["R", (1, "-"), ("-", 1), (2, "-"), "P", "P"],
}


def print_jobs(sequence):
    def value(x):
        return 17 if x == "-" else int(str(x).removeprefix("!"))

    generation = 0
    for event in sequence:
        submit, printed = (12, 45) if event in ("R", "P") else event
        blocked = str(submit).startswith("!")
        retry = str(printed).startswith("!")
        pins = dict(rst=int(event == "R"), purge=int(event == "P"),
                    submit=int(submit != "-"), number=value(submit), busy=int(blocked),
                    printed=int(printed != "-"), ticket=value(printed), retry=int(retry))

        def observe():
            return dict(available=int(not blocked), final_copy=int(not retry),
                        issued=(pins["number"] + generation * 32) % 64)

        prior = observe()
        generation = 0 if event == "R" else (generation + (event == "P")) % 2
        yield pins, prior, observe()


def transactions(rows, *, printing=False):
    for step, (pins, before, *_) in enumerate(rows, 1):
        if printing:
            clear = pins["rst"] or pins["purge"]
            issue = before["issued"] if pins["submit"] and before["available"] else None
            paid = pins["ticket"] if pins["printed"] and before["final_copy"] else None
        else:
            clear = pins["rst"] or pins["cancel"]
            issue = pins["number"] if pins["reserve"] and before["space"] else None
            paid = before["returned"] if pins["reclaim"] and before["offered"] else None
        yield step, clear, issue, paid


def expected(rows, *, printing=False):
    """Pair nth acceptance with nth delivery in each uninterrupted epoch."""
    first = None
    credits = []
    offset = total = cancelled = peak = issued = 0
    for n, clear, issue, paid in transactions(rows, printing=printing):
        if clear:
            cancelled += len(credits) - offset
            credits, offset = [], 0
            continue
        if paid is not None:
            expected_id = credits[offset] if offset < len(credits) else None
            if paid != expected_id:
                first = dict(sample=n, phase="before", expected=expected_id, actual=paid)
                break
            offset += 1
            total += 1
        if issue is not None:
            credits.append(issue)
            issued += 1
        peak = max(peak, len(credits) - offset)
    pending = credits[offset:]
    if first:
        status = "counterexample"
    elif pending:
        status = "pending"
    elif not issued:
        status = "not_triggered"
    elif not total:
        status = "unobserved"
    else:
        status = "sampled"
    return dict(status=status, first=first, accepted=issued, delivered=total,
                pending=pending, cancelled=cancelled, peak=peak)


def stall_first(rows):
    """Compare successive visible returns after every valid, stalled sample."""
    for sample, (older, newer) in enumerate(zip(rows, rows[1:]), 2):
        pins, prior, *_ = older
        now, actual, *_ = newer
        if pins["rst"] or pins["cancel"] or now["rst"] or now["cancel"]:
            continue
        if prior["offered"] and not pins["reclaim"]:
            if not actual["offered"] or actual["returned"] != prior["returned"]:
                return dict(sample=sample, phase="before", expected=prior["returned"],
                            actual=actual["returned"])
