"""Independent pin models and forward search for the two sealed assignments."""

# B: book, P: permit, S: simultaneous book and permit, R: reset with both set.
RESERVATIONS = {
    "no_ticket_needed": "R..PP..",
    "no_time_left": "R.B..",
    "reset_on_deadline": "RB..R...",
    "permitted": "RBPB.P.",
    "deadline": "R.B..P..",
    "late": "RB...P.",
    "turnover": "RBS...P.",
    "oldest_fault": "RBSR.B.B.P",
}

# A: accepted, W: saved, H: blocked, T: retry, X: simultaneous, R: reset with both.
ARCHIVES = {
    "busy": "RHHWHTW",
    "early": "RAW...",
    "deadline": "RA..W.",
    "retry": "RA.TTW",
    "late": "RA...W",
    "cancel": "RA..R...",
    "pending": "RW.A..",
    "same": "RX...",
    "overlap": "RAAAW..",
    "renewed": "RAX...W",
    "consecutive": "RAAA.W.",
    "recovery": "RA.R.AW.",
    "restart": "RA.R.A..T",
    "head": "RA..X.W.",
    "pending_after_cancel": "RA..RA.",
    "mixed": "RAWR.AAX..TW",
}


def requests(text):
    return [dict(rst=int(c == "R"), book=int(c in "BSR"), permit=int(c in "PSR"))
            for c in text]


def booking(inputs, variant):
    """Track an arrival timestamp, independent of the DUT's delay registers."""
    deadline = 4 if variant == "delayed" else 3
    arrival = None
    for cycle, pins in enumerate(inputs, 1):
        due = arrival is not None and cycle - arrival == deadline
        issued = arrival is not None and (pins["permit"] or (variant != "broken" and due))
        accept = pins["book"] and (arrival is None or issued)
        yield pins, dict(admit=int(accept), ticket=int(issued))
        if pins["rst"]:
            arrival = None
        elif accept:
            arrival = cycle
        elif issued or due:
            arrival = None


def archive(text):
    for i, char in enumerate(text):
        pins = dict(rst=int(char == "R"), record_in=int(char in "AXHR"), busy=int(char == "H"),
                    commit_in=int(char in "WXRT"), retry=int(char == "T"))
        observed = dict(accepted=int(char in "AXR"), saved=int(char in "WXR"),
                        seen=int(i and text[i-1] in "AXH"))
        yield pins, observed


def expected(rows, trigger, response):
    """Look ahead from each trigger independently, then score the first failing prefix."""
    triggers = [n for n, (pins, obs) in enumerate(rows, 1) if not pins["rst"] and obs[trigger]]
    answers = {}
    for n in triggers:
        for k in range(n + 1, n + 4):
            if k > len(rows):
                break
            pins, obs = rows[k - 1]
            if pins["rst"] or obs[response]:
                answers[n] = ("cancel" if pins["rst"] else "ok", k)
                break
        else:
            answers[n] = ("miss", n + 3)

    first = None
    stop = len(rows) + 1
    for n, (action, k) in answers.items():
        if action == "miss":
            first = dict(triggered_at=n, sample=k, phase="before")
            stop = k
            break
    started = [n for n in triggers if n < stop]
    settled = {n: action for n, (action, k) in answers.items() if k < stop}
    pending = [n for n in started if n not in settled]
    fulfilled = sum(action == "ok" for action in settled.values())
    if first:
        status = "counterexample"
    elif pending:
        status = "pending"
    elif not started:
        status = "not_triggered"
    elif fulfilled:
        status = "sampled"
    else:
        status = "unobserved"
    return dict(status=status, first=first, triggered=len(started), pending=pending,
                fulfilled=fulfilled, cancelled=len(settled) - fulfilled)
