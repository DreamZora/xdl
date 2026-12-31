"""Read-only integer bounds on a subset of checked Xumi IR expression DAGs."""
from functools import lru_cache


class Unknown(Exception):
    """The requested mathematical range needs information we do not have."""


def limits(bits, signed):
    scale = 1 << (bits - signed)
    return (-scale if signed else 0), scale - 1


def decode(value, width, signed):
    lo, _ = limits(width, signed)
    return (value - lo) % (1 << width) + lo


def union(intervals):
    spans = list(intervals)
    return min(a for a, _ in spans), max(b for _, b in spans)


def inside(span, allowed):
    return allowed[0] <= span[0] <= span[1] <= allowed[1]


class Cone:
    """Select one wire, output or register update and an explicit interpretation.

    Bounds are supplied for inputs and *current* register values. Keep the
    unwrapped mathematical result at a terminal adder (including mux arms).
    Never use a wrapped intermediate to prove the surrounding operation safe.
    """

    def __init__(self, graph, signal, signed, *, unsigned=()):
        self.nodes = graph["nodes"]
        self.signals = graph["signals"]
        self.signed = signed
        self.unsigned = frozenset(unsigned)
        item = self.signals[signal]
        self.root = next(item[key] for key in ("bind", "drive", "next") if key in item)
        self.site = dict(file=graph["source"], signal=signal, **self.nodes[self.root]["at"])

    def _resolve(self, i):
        n = self.nodes[i]
        if n["op"] == "ref":
            ref = self.signals[n["signal"]]
            if "bind" in ref:
                return self._resolve(ref["bind"])
        return n

    def _extension(self, head, tail):
        # A chain of copies of the very same operand's sign bit.
        n = self._resolve(head)
        if n["op"] == "cat":
            return all(self._extension(x, tail) for x in n["args"])
        if n["op"] != "bit_at" or n["low"] != self.nodes[tail]["width"] - 1:
            return False
        a, b = self._resolve(n["args"][0]), self._resolve(tail)
        return a["id"] == b["id"] or (a["op"] == b["op"] == "ref" and a["signal"] == b["signal"])

    def evaluate(self, assumptions):
        def signed(n, name=None):
            return (self.signed and n["type"] != "bit"
                    and n.get("signal", name) not in self.unsigned)

        for name, bound in assumptions.items():
            s = self.signals[name]
            if s["role"] not in ("register", "input") or not inside(bound, limits(s["width"], signed(s, name))):
                raise ValueError(f"invalid source assumption: {name} {bound}")

        @lru_cache(None)
        def visit(i, terminal=False):
            n = self.nodes[i]
            width, neg = n["width"], signed(n)
            full = limits(width, neg)
            op, args = n["op"], n["args"]
            if op == "ref":
                key = n["signal"]
                signal = self.signals[key]
                if "bind" in signal:
                    return visit(signal["bind"], terminal)
                if signal["role"] not in ("register", "input"):
                    raise Unknown(f"unresolved source {key}")
                return assumptions.get(key, full)
            if op == "const":
                value = decode(n["value"], width, neg)
                return value, value
            if op == "mux":
                c, yes, no = args
                lo, hi = visit(c)
                if lo == hi:
                    return visit(yes if lo else no, terminal)
                return union((visit(yes, terminal), visit(no, terminal)))
            if op in ("slice", "bit_at"):
                (src,) = args
                lo, hi = visit(src)
                low = n["low"]
                if lo == hi:
                    v = decode(lo >> low, width, neg)
                    return v, v
                if low + width == self.nodes[src]["width"] and signed(self.nodes[src]) == neg:
                    return lo >> low, hi >> low
                return full
            if op == "cat":
                head, tail = args
                if neg and signed(self.nodes[tail]) and self._extension(head, tail):
                    return visit(tail)
                raise Unknown("concatenation is not proven to sign-extend the operand")
            if op not in ("+%", "-%", "&", "|", "==", "!="):
                raise Unknown(f"unsupported operator {op}")
            (a, b), (c, d) = map(visit, args)
            if op in ("+%", "-%"):
                result = (a+c, b+d) if op == "+%" else (a-d, b-c)
                if not terminal and not inside(result, full):
                    raise Unknown(f"intermediate wrap at {n['at']['line']}:{n['at']['column']}")
                return result
            if op == "&" and (a == b == 0 or c == d == 0):
                return 0, 0
            if a != b or c != d:
                return full
            # Equality compares raw bit patterns, even for a selector whose
            # caller-specified interpretation differs from a literal.
            if op in ("==", "!="):
                mask = (1 << self.nodes[args[0]]["width"]) - 1
                v = int(((a & mask) == (c & mask)) == (op == "=="))
            else:
                v = decode(a & c if op == "&" else a | c, width, neg)
            return v, v

        return visit(self.root, True)


def check(cone, width, domains, probes=(), *, wrap=False, allowed=None):
    """Classify a candidate width. A loose upper bound cannot establish failure."""
    target = limits(width, cone.signed)
    allowed = target if allowed is None else allowed
    if not inside(allowed, target) or not domains:
        raise ValueError("invalid target range or empty domain")
    result = dict(site=cone.site, bits=width, signed=cone.signed, allowed=list(allowed))
    try:
        bound = union(cone.evaluate(box) for box in domains)
    except Unknown as err:
        return dict(result, status="unknown", reason=str(err))
    result["bound"] = list(bound)
    if inside(bound, allowed):
        return dict(result, status="safe")
    for probe in probes:
        if not any(all(k in probe and a <= probe[k] <= b for k, (a, b) in box.items())
                   for box in domains):
            raise ValueError(f"out-of-scope probe {probe}")
        lo, hi = cone.evaluate({key: (v, v) for key, v in probe.items()})
        if lo == hi and not inside((lo, hi), allowed):
            raw = decode(lo, width, cone.signed)
            return dict(result, status="intentional_wrap" if wrap and raw != lo else "counterexample",
                        witness=dict(inputs=probe, exact=lo, encoded=raw))
    return dict(result, status="unknown", reason="bound escapes target without a concrete witness")
