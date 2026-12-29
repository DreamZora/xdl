"""Transaction reference for the paired command/argument fanout."""

from collections import Counter, deque
from random import Random

from experiments.rtl_map.audit import require
from experiments.stage13.cases import Case


def dispatch(width, arg_width):
    inputs = dict(clk=1, rst=1, valid_a=1, data_a=width, valid_b=1, data_b=width,
                  valid_arg=1, arg=arg_width, ready_unit=1, ready_log=1)
    total = 1 + width + arg_width
    outputs = dict(ready_a=1, ready_b=1, ready_arg=1, valid_unit=1, data_unit=total,
                   valid_log=1, data_log=total)
    rng = Random(9702)
    senders = {}
    order = deque(("a", "b"))
    commands, args = deque(), deque()
    copies = {"unit": deque(), "log": deque()}
    counts = Counter()
    rows = []

    def observe():
        # Empty arbiter presents ready_a only. The source identity wins a stall,
        # even if the other command becomes available during it.
        winner = next((k for k in order if k in senders), "a")
        free = all(not q or pins["ready_" + k] for k, q in copies.items())
        publish = bool(commands and args and free)
        pins_out = dict(ready_arg=int(not args or publish))
        for src in ("a", "b"):
            pins_out["ready_" + src] = int(src == winner and (not commands or publish))
        for dest, q in copies.items():
            pins_out["valid_" + dest] = int(bool(q))
            pins_out["data_" + dest] = q[0] if q else 0
        return pins_out, winner, publish

    for step in range(512):
        if step < 22:
            offers = ("a", "b", "arg")
        elif step < 480:
            offers = [s for s in ("a", "b", "arg") if rng.randrange(3)]
        else:
            # Pad the shorter stream, then drain. Count commands still at producers.
            skew = len(commands) + sum(k in senders for k in order) - len(args) - ("arg" in senders)
            offers = ["arg"] if skew > 0 else ["b"] if skew < 0 else []
        for src in offers:
            senders.setdefault(src, rng.getrandbits(arg_width if src == "arg" else width))
        pins = dict(rst=int(step in (0, 21, 121, 319)))
        for src in ("a", "b", "arg"):
            pins["valid_" + src] = int(src in senders)
            pin = "arg" if src == "arg" else "data_" + src
            pins[pin] = senders.get(src, 0)
        for dest in copies:
            if step < 22:
                ready = dest == "unit" or step < 17
            else:
                ready = step >= 480 or rng.randrange(3) != 0
            pins["ready_" + dest] = int(ready)

        before, winner, publish = observe()
        accepted = []
        if pins["rst"]:
            for dest, q in copies.items():
                counts["cancel_" + dest] += len(q)
                q.clear()
            commands.clear()
            args.clear()
            order = deque(("a", "b"))
            accepted.extend(senders)
        else:
            for dest, q in copies.items():
                if q and pins["ready_" + dest]:
                    q.popleft()
                    counts[dest] += 1
                    counts["replace_" + dest] += publish
            if publish:
                packed = (commands.popleft() << arg_width) | args.popleft()
                for q in copies.values():
                    q.append(packed)
                counts["pairs"] += 1
            if winner in senders:
                order.remove(winner)
                if before["ready_" + winner]:
                    if step <= 16:
                        require(winner == ("a" if step % 2 else "b"), "unfair arbitration")
                    order.append(winner)
                    commands.append((int(winner == "b") << width) | senders[winner])
                    accepted.append(winner)
                    counts[winner] += 1
                else:
                    order.appendleft(winner)
                    counts["stalls"] += 1
            if "arg" in senders and before["ready_arg"]:
                args.append(senders["arg"])
                accepted.append("arg")
        # Hold input pins through the sampled edge, including the just accepted item.
        rows.append((pins, observe()[0], before))
        for src in accepted:
            del senders[src]

    require(not (senders or commands or args or any(copies.values())), "undrained traffic")
    for dest in copies:
        require(counts[dest] + counts["cancel_" + dest] == counts["pairs"], "lost copy")
        require(counts["replace_" + dest] > 0, "replacement not exercised")
    require(counts["cancel_log"] and counts["stalls"] and counts["unit"] != counts["log"],
            "missing one-sided cancellation")
    return Case("dispatch", dict(W=width, P=arg_width), inputs, outputs, rows), dict(counts)
