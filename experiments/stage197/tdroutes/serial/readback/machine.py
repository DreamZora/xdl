"""Serial replay over resolved physical pins. An unconnected effective input is unknown."""
from dataclasses import dataclass
from itertools import product
from pathlib import Path
import re

from frames import check

X = 2
ONE, ZERO, OPEN = "@one", "@ground", "@open"
KEY, RX, TX = "@key_n", "@rx", "@tx"


@dataclass
class Register:
    data: str
    reset: str
    value: int
    enable: str


def phases():
    """Parse the frozen 34 phases, preserving the stopped-high tick."""
    lines = Path("/test.xumb").read_text().splitlines()
    text = [s for line in lines if (s := line.split("//")[0].strip())]
    check(text[:2] == ["clock clk period 2 high 1 first 1", "driver run { drive key_n=1 drive rx=1 }"],
          "clock or driver")
    rows = []
    for line in text[2:]:
        span, stop, run, key, rx, sync, want = re.fullmatch(
            r"phase ([\d_]+)\s+\{ (stop clk )?(?:(use run)|drive key_n=([01]) drive rx=([01]))"
            r"( on rising\(clk\))? expect after.tx==([01]) \}", line).groups()
        rows.append((int(span), bool(stop), int(key) if not run else 1, int(rx) if not run else 1,
                     bool(sync), int(want)))
    check(len(rows) == 34 and sum(r[0] for r in rows) == 265013, "frozen stimulus")
    return rows


def expand(nodes, truth):
    """Collapse tied inputs, then conservatively evaluate X via both cofactors."""
    unique = list(dict.fromkeys(nodes))
    check(1 <= len(unique) <= 5 and len(truth) == 1 << len(nodes), "logic arity")
    index = [unique.index(n) for n in nodes]
    values = {}
    for args in product((0, 1), repeat=len(unique)):
        row = sum(args[k] << i for i, k in enumerate(index))
        values[args] = int(truth[row])

    def resolve(args):
        if args in values:
            return values[args]
        i = args.index(X)
        lo, hi = (resolve(args[:i]+(v,)+args[i+1:]) for v in (0, 1))
        return lo if lo == hi else X

    return unique, [resolve(args) for args in product((0, 1, X), repeat=len(unique))]


def schedule(regs, functions):
    check(TX in regs and len(regs) == 73 and len(functions) == 88, "machine inventory")
    start = [q for q, reg in regs.items() if reg.reset == KEY]
    local = [q for q, reg in regs.items() if reg.reset != KEY]
    last, = {regs[q].reset for q in local}
    check(len(start) == 2 and last in start, "release fanout")
    first, = set(start)-{last}
    check(regs[first] == Register(ZERO, KEY, 1, ONE) and regs[last] == Register(first, KEY, 1, ONE),
          "release sampling")
    meta, = [q for q, r in regs.items() if r.data == RX]
    sampled, = [q for q, r in regs.items() if r.data == meta]
    check(all(regs[q].reset == last and regs[q].enable == ONE for q in (meta, sampled)), "RX sampling")

    outputs = [*regs, ZERO, ONE, OPEN, RX]
    index = {name: i for i, name in enumerate(outputs)}
    check(len(index) == len(outputs) and index.keys().isdisjoint(functions), "multiple sources")
    operations = []
    pending = dict(functions)
    while pending:
        n = len(pending)
        for dest, (inputs, truth) in list(pending.items()):
            if not all(s in index for s in inputs):
                continue
            nodes, table = expand(inputs, truth)
            positions = [index[p] for p in nodes]
            # A leading ground address pads only the evaluator's index,
            # never a physical input. Each lookup stays inside its own table.
            digits = [index[ZERO]]*(5-len(positions))+positions
            operations.append((len(index), *digits, table))
            index[dest] = len(index)
            del pending[dest]
        check(len(pending) < n, "unresolved logic source")
    reset = [r.value for r in regs.values()]
    wiring = [(index[q], index[r.data], index[r.enable]) for q, r in regs.items() if q in local]
    return index, operations, reset, wiring, (first, last, meta, sampled)


def received(bits):
    """Mid-bit decode is an extra check; the phase oracle covers every sample."""
    words = []
    for epoch, count in zip(bits, (3, 1), strict=True):
        for i in range(count):
            for b in range(2):
                start = (i+1)*24000 + b*6250
                row = [epoch[start+n*625+312] for n in range(10)]
                if X in row:
                    words.append("unknown")
                elif row[0] != 0 or row[-1] != 1:
                    words.append("frame error")
                else:
                    words.append(f"{sum(v<<i for i, v in enumerate(row[1:-1])):02X}")
    return words


def run(regs, functions, *, open_input=X, rx_high=False, first_only=False):
    index, operations, reset, wiring, stages = schedule(regs, functions)
    first, last, meta, sampled = [index[q] for q in stages]
    tx, rx = index[TX], index[RX]
    values = [X] * len(index)
    values[index[ZERO]], values[index[ONE]], values[index[OPEN]] = 0, 1, open_input
    event = 0
    level = False
    windows = []
    coverage = []
    wrong = unknown = 0
    first_bad = first_x = None
    for i, (duration, stop, key, data, only_rising, want) in enumerate(phases()):
        tests = 0
        if not key:
            windows.append([])
            edge = 0
        for _ in range(duration):
            toggled = event > 0 and not stop
            if toggled:
                level = not level
            rising = toggled and level
            if not key:
                values[:len(reset)] = reset
            elif rising:
                edge += 1
                values[rx] = 1 if rx_high else data
                was = values[last]
                old = values[first]
                old_meta = values[meta]
                if not was:
                    for dest, a, b, c, d, e, table in operations:
                        values[dest] = table[81*values[a]+27*values[b]+9*values[c]+3*values[d]+values[e]]
                    # Sample every D, CE and old Q before committing any Q.
                    update = []
                    for q, src, gate in wiring:
                        enable = values[gate]
                        sample = values[src] if enable == 1 else values[q]
                        if enable == X and values[q] != values[src]:
                            sample = X
                        update.append((q, sample))
                    for q, value in update:
                        values[q] = value
                    check(values[meta] == values[rx] and values[sampled] == old_meta, "RX old Q")
                    windows[-1].append(values[tx])
                values[first], values[last] = 0, old
                if edge <= 2:
                    check((values[first], values[last]) == (0, 2-edge) and was, "release timing")
            if rising or not only_rising:
                tests += 1
                if values[tx] != want:
                    at = dict(tick=event, phase=i+1, expected=want, actual=values[tx])
                    if values[tx] == X:
                        first_x = first_x or at
                        unknown += 1
                    else:
                        first_bad = first_bad or at
                        wrong += 1
                    if first_only:
                        return at
            event += 1
        coverage.append(tests)
    check(not first_only, "missed fault")
    check(all(coverage) and sum(coverage) == 132508 and list(map(len, windows)) == [96001, 36500],
          "event coverage")
    return dict(ticks=event, checks=sum(coverage), phases=coverage, wrong=wrong, unknown=unknown,
                first_wrong=first_bad, first_unknown=first_x, words=received(windows))
