"""Bounded, read-only range checks on checked Xumi IR. No source parsing."""

from itertools import product
from math import prod
import operator

from ..ir import MODULE_FORMATS, PROJECT_FORMATS

DEFAULT_LIMIT = 262144
_BINARY = {
    "&": operator.and_, "|": operator.or_, "^": operator.xor,
    "==": operator.eq, "!=": operator.ne, "<": operator.lt, ">": operator.gt,
    "<=": operator.le, ">=": operator.ge,
}


def _limits(bits, signed):
    if type(bits) is not int or not 1 <= bits <= 65536:
        raise ValueError("expected width in 1..65536")
    high = 1 << (bits - signed)
    return [-high if signed else 0, high - 1]


def _decode(value, bits, signed):
    mask = 1 << bits
    raw = value % mask
    return raw - mask if signed and raw >= mask // 2 else raw


def _interval(name, span, full):
    lo, hi = span
    if type(lo) is not int or type(hi) is not int or not full[0] <= lo <= hi <= full[1]:
        raise ValueError(f"{name}: expected ordered interval inside {full}, got {span}")
    return [lo, hi]


class _Unknown(Exception):
    def __init__(self, reason, node):
        super().__init__(reason)
        self.node = node


def _site(node):
    return dict(op=node["op"], **node["at"])


class _Cone:
    """Follow combinational dependencies. Register references mean old values."""

    def __init__(self, graph, signal, signed):
        if graph["format"] in PROJECT_FORMATS:
            graph = graph["definitions"][graph["top"]]
        if graph["format"] not in MODULE_FORMATS:
            raise ValueError("expected checked Xumi module or project IR (v1 or v2)")
        self.signals, self.nodes = graph["signals"], graph["nodes"]
        item = self.signals.get(signal, {})
        self.root = next((item[k] for k in ("bind", "drive", "next") if k in item), None)
        if self.root is None:
            raise ValueError(f"{signal}: expected a wire, driven output or register update")
        self.signed = signed
        self.bits = item["width"]
        self.site = dict(file=graph["source"], module=graph["module"],
                         parameters=graph["parameters"], signal=signal,
                         **_site(self.nodes[self.root]))
        self.sources = {}
        self.references = {}

    def is_signed(self, item):
        # --signed is an explicit interpretation of legacy uint data.
        # New sint nodes carry their own arithmetic intent across bitcasts.
        return item["type"].startswith("sint[") or (self.signed and item["type"] != "bit")

    def collect(self):
        pending, seen = [self.root], set()
        while pending:
            i = pending.pop()
            if i in seen:
                continue
            seen.add(i)
            node = self.nodes[i]
            if node["id"] != i or i < 0:
                raise ValueError(f"invalid IR node index {i}")
            pending.extend(node["args"])
            if node["op"] == "ref":
                name = node["signal"]
                self.references[name] = i
                s = self.signals[name]
                if "bind" in s:
                    pending.append(s["bind"])
                elif s["role"] in ("register", "input"):
                    self.sources[name] = s
                else:
                    raise _Unknown(f"unsupported source {name} ({s['role']})", node)

    def domains(self, unsigned, assume):
        unused = (set(unsigned) | set(assume)) - self.sources.keys()
        if unused:
            raise ValueError(f"not an input or current register of this expression: {sorted(unused)}")
        domains = {}
        for name, src in sorted(self.sources.items()):
            signed = self.is_signed(src) and name not in unsigned
            full = _limits(src["width"], signed)
            span = _interval(name, assume[name], full) if name in assume else full
            domains[name] = dict(role=src["role"], bits=src["width"], signed=signed,
                                 origin="caller" if name in assume else "type", span=span)
        return domains

    def evaluate(self, point, numerator):
        # Preserve the selected terminal arithmetic result through muxes and
        # aliases. Other consumers must see encoded bits, never an unbounded
        # value passed off as hardware. Reject lost intermediate carries.
        cache = {}

        def raw(i):
            value, site = visit(i)
            node = self.nodes[i]
            bits = node["width"]
            if value != _decode(value, bits, self.is_signed(node)):
                raise _Unknown("intermediate wrap", site)
            return value % (1 << bits)

        def visit(i):
            if i not in cache:
                cache[i] = compute(self.nodes[i])
            return cache[i]

        def compute(n):
            op, args = n["op"], n["args"]
            bits = n["width"]
            signed = self.is_signed(n)
            if op == "ref":
                name = n["signal"]
                s = self.signals[name]
                if "bind" in s:
                    return visit(s["bind"])
                value = point[name]
            elif op == "const":
                value = n["value"]
            elif op == "mux":
                cond, yes, no = args
                return visit(yes if raw(cond) else no)
            elif op in ("slice", "bit_at"):
                value = raw(args[0]) >> n["low"]
            elif op == "cat":
                a, b = args
                value = (raw(a) << self.nodes[b]["width"]) | raw(b)
            elif op in ("+%", "-%"):
                a, b = (_decode(raw(j), bits, signed) for j in args)
                return (a + b if op == "+%" else a - b), n
            elif op == "+&" and not signed:
                value = raw(args[0]) + raw(args[1])
            elif op in ("umul", "smul"):
                # Input signedness is part of the operation. Interpret the
                # full output pattern in the caller's reporting convention.
                a, b = (_decode(raw(j), self.nodes[j]["width"], op == "smul") for j in args)
                value = a * b
            elif op in _BINARY:
                # Xumi compares raw bit strings even in two's-complement reports.
                value = _BINARY[op](raw(args[0]), raw(args[1]))
            elif op == "!":
                value = int(not raw(args[0]))
            else:
                raise _Unknown(f"unsupported operator {op} for selected interpretation", n)
            return _decode(value, bits, signed), n

        exact, site = visit(self.root)
        if numerator is None:
            return exact, site, None
        i = self.references[numerator]
        return exact, site, _decode(raw(i), self.nodes[i]["width"], self.is_signed(self.nodes[i]))


def check(graph, signal, *, bits=None, signed=False, unsigned=(), assume=None,
          allowed=None, intentional_wrap=False, round_even=None, limit=DEFAULT_LIMIT):
    """Check the mathematical terminal result and its actual and proposed encodings.

    `assume` maps source names to inclusive integer pairs. `round_even` is an
    optional (numerator signal, fractional bits) contract, before any clipping.
    """
    cone = _Cone(graph, signal, signed)
    if type(limit) is not int or limit < 1:
        raise ValueError("expected positive enumeration limit")
    bits = cone.bits if bits is None else bits
    signed = signed or cone.is_signed(cone.nodes[cone.root])
    target = _limits(bits, signed)
    if intentional_wrap and (bits != cone.bits or allowed is not None or round_even is not None):
        raise ValueError("intentional wrap requires actual width and no extra contract")
    if signed and cone.nodes[cone.root]["type"] == "bit":
        raise ValueError("bit is a control, not a signed integer")
    allowed = target if allowed is None else _interval("allowed", allowed, target)
    result = dict(site=cone.site, ir_bits=cone.bits, bits=bits, signed=signed,
                  allowed=allowed, intentional_wrap=intentional_wrap, checked=0, limit=limit)
    try:
        cone.collect()
    except _Unknown as err:
        return dict(result, status="unknown", reason=str(err), at=_site(err.node))
    domains = cone.domains(unsigned, assume or {})
    spans = [src["span"] for src in domains.values()]
    count = prod(hi - lo + 1 for lo, hi in spans)
    result.update(domains=domains, points=count)
    numerator = None
    if round_even is not None:
        numerator, shift = round_even
        if numerator not in cone.references or type(shift) is not int or not 1 <= shift <= 65536:
            raise ValueError("expected a referenced numerator and 1..65536 fractional bits")
        operand = cone.signals[numerator]
        if (operand["type"] == "bit" or cone.is_signed(operand) != signed
                or (signed and numerator in unsigned)):
            raise ValueError("numerator must be a word with the result's interpretation")
        scale = 1 << shift
        result["round_even"] = dict(numerator=numerator, fractional_bits=shift)
    if count > limit:
        return dict(result, status="unknown", reason="enumeration limit exceeded")

    failure = None
    ties = max_error = max_actual = max_encoded = mismatches = losses = 0
    for values in product(*(range(lo, hi + 1) for lo, hi in spans)):
        point = dict(zip(domains, values))
        try:
            exact, node, num = cone.evaluate(point, numerator)
        except _Unknown as err:
            return dict(result, status="unknown", reason=str(err), at=_site(err.node), inputs=point)
        if not result["checked"]:
            low = high = exact
        low, high = min(low, exact), max(high, exact)
        result["checked"] += 1
        encoded = _decode(exact, bits, signed)
        actual = _decode(exact, cone.bits, signed)
        reason = None
        if actual != exact or encoded != exact:
            reason = "overflow"
            losses += 1
        elif not allowed[0] <= exact <= allowed[1]:
            reason = "outside allowed interval"
        if numerator is not None:
            quotient, rem = divmod(num, scale)
            half = rem * 2 == scale
            expected = quotient + int(2 * rem > scale or (half and quotient % 2))
            ties += half
            max_error = max(max_error, abs(num - exact * scale))
            max_actual = max(max_actual, abs(num - actual * scale))
            max_encoded = max(max_encoded, abs(num - encoded * scale))
            if expected != exact:
                reason = reason or "rounding mismatch"
                mismatches += 1
        if reason and failure is None:
            failure = dict(reason=reason, inputs=point, at=_site(node),
                           exact=exact, encoded=encoded, actual=actual)
            if numerator is not None:
                failure.update(numerator=num, expected=expected)

    result.update(bound=[low, high], overflows=losses)
    if numerator is not None:
        result["round_even"].update(ties=ties, mismatches=mismatches,
                                    max_abs_error=[max_error, scale],
                                    max_actual_abs_error=[max_actual, scale],
                                    max_encoded_abs_error=[max_encoded, scale])
    if failure is None:
        return dict(result, status="safe")
    status = "intentional_wrap" if intentional_wrap else "counterexample"
    return dict(result, status=status, witness=failure)
