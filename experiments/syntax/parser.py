"""Shared expression parser and declaration checks for the XDL comparison."""

import re

from .constraints import parse_constraints
from .design import Design, Domain, Latch
from .instances import parse_instance
from .ir import Expr, Token
from .values import Integer, binary, builtin, fit, mux, natural
from .verify_ir import verify

IDENT = re.compile(r"[A-Za-z_][A-Za-z_0-9]*")
LEX = re.compile(
    rf"//[^\n]*|{IDENT.pattern}|[0-9]+(?:_[0-9]+)*|[+-]%|\+&|<-|[=!<>]=|\S"
)
KEYWORDS = set("""
module inst in out pos where const domain none async sync rising falling both reset high low latch follow reg let state step if else
comb emit next drive clock bit uint bits exact_div bit_at slice cat async_sync sync_level
""".split())
PRECEDENCE = {
    "|": 2, "^": 3, "&": 4,
    "==": 5, "!=": 5, "<": 5, "<=": 5, ">": 5, ">=": 5,
    "+": 6, "-": 6, "+&": 6, "+%": 6, "-%": 6, "*": 7,
}


def tokenize(text):
    tokens = []
    for line_no, line in enumerate(text.split("\n"), 1):
        for match in LEX.finditer(line):
            lexeme = match[0]
            if lexeme.startswith("//"):
                break
            tokens.append(Token(lexeme, line_no, match.start() + 1))
    tokens.append(Token("<end>", line_no, len(line) + 1))
    return tokens


class Parser:
    def __init__(self, text, *, tokens=None, resolve=None, path=None):
        self.tokens = tokenize(text) if tokens is None else tokens
        self.resolve = resolve
        self.path = path
        self.index = 0
        self.locations = {}
        self.constants = {}
        self.readable = {}  # Types of inputs, registers and earlier lets.
        self.out_types = {}
        self.reg_types = {}
        self.params = {}
        self.domain = None
        self.named = False
        self.levels = {}

    @property
    def here(self):
        return self.tokens[self.index]

    def eat(self, text):
        if self.here.text != text:
            return False
        self.index += 1
        return True

    def need(self, text):
        at = self.here
        if not self.eat(text):
            at.error("E_SYNTAX", f"expected {text!r}")
        return at

    def name(self, declare=False):
        at = self.here
        name = at.text
        if not IDENT.fullmatch(name) or name in KEYWORDS:
            at.error("E_NAME", "expected an identifier")
        if declare:
            if name in self.locations:
                at.error("E_DUP", f"duplicate declaration of {name}")
            self.locations[name] = at
        self.index += 1
        return name

    def atom(self, hint):
        at = self.here
        if self.eat("("):
            result = self.expr(hint)
            self.need(")")
            return result
        if self.eat("!"):
            arg = fit(self.atom("bit"), "bit", at)
            return Expr("!", "bit", at, (arg,))
        if at.text[0].isdigit():
            self.index += 1
            return Integer(int(at.text), at)
        if not IDENT.fullmatch(at.text):
            at.error("E_SYNTAX", "expected an expression")
        self.index += 1
        if self.eat("("):
            args = [self.expr()]
            while self.eat(","):
                args.append(self.expr())
            self.need(")")
            return builtin(at, args)
        name = at.text
        if self.eat("."):
            at = self.here
            name = f"{name}.{self.name()}"
        if name in self.constants:
            return Integer(self.constants[name], at)
        kind = self.readable.get(name)
        if kind is None:
            at.error("E_NAME", f"unknown or unreadable value {name}")
        if kind == "clock":
            at.error("E_CLOCK", "clock used as data")
        if kind == "reset" or (
            self.domain is not None and name == self.design.domains[self.domain].reset
        ):
            at.error("E_RESET", "reset used as data")
        self.check_owner(at, name)
        return Expr("ref", kind, at, value=name)

    def check_owner(self, at, name):
        owner = self.design.owners.get(name)
        if owner is not None and owner != self.domain:
            at.error("E_CDC", f"{name} belongs to {owner}, accessed from {self.domain}")

    def expr(self, hint=None, minimum=1):
        lhs = self.atom(hint)
        while (level := PRECEDENCE.get(self.here.text, 0)) >= minimum:
            op = self.here
            self.index += 1
            lhs = binary(op, lhs, self.expr(minimum=level + 1))
        at = self.here
        if minimum == 1 and self.eat("?"):
            yes = self.expr(hint)
            self.need(":")
            return mux(lhs, yes, self.expr(hint), at, hint)
        return lhs

    def typed(self, kind):
        at = self.here
        return fit(self.expr(kind), kind, at)

    def constant(self):
        at = self.here
        return natural(self.expr(), at)

    def kind(self):
        if self.eat("bit"):
            return "bit"
        at = self.need("uint")
        self.need("[")
        n = self.constant()
        self.need("]")
        if not n:
            at.error("E_RANGE", "uint width must be positive")
        return n

    def header(self, overrides):
        self.parameters(overrides)
        self.interface()

    def parameters(self, overrides):
        self.need("module")
        module_at = self.here
        self.design = Design(
            self.name(), module_at, params=self.params, locations=self.locations,
            registers=self.reg_types, outputs=self.out_types,
        )
        if self.eat("["):
            while True:
                at = self.here
                name = self.name(declare=True)
                self.need(":")
                self.need("pos")
                self.need("=")
                default = self.constant()
                value = overrides.get(name, default)
                if default < 1 or type(value) is not int or value < 1:
                    at.error("E_PARAM", f"expected positive {name}, got {value} (default {default})")
                self.params[name] = self.constants[name] = value
                if not self.eat(","):
                    break
            self.need("]")
        extra = overrides.keys() - self.params.keys()
        if extra:
            self.here.error("E_PARAM", f"unknown parameters {sorted(extra)}")

    def interface(self):
        d = self.design
        self.need("(")
        while True:
            is_input = self.eat("in")
            if not is_input:
                self.need("out")
            name = self.name(declare=True)
            self.need(":")
            if is_input and self.here.text in ("clock", "reset"):
                kind = self.here.text
                self.index += 1
            else:
                kind = self.kind()
                if self.eat("@"):
                    d.owners[name] = "async" if self.eat("async") else self.name()
            if is_input:
                d.inputs[name] = self.readable[name] = kind
            else:
                self.out_types[name] = kind
            if not self.eat(","):
                break
        self.need(")")
        d.constraints = parse_constraints(self)
        self.need("{")
        while self.eat("const"):
            name = self.name(declare=True)
            self.need("=")
            self.constants[name] = self.constant()
        if self.here.text == "domain":
            self.named = True
            self.domain_declarations()
            return
        if d.owners:
            self.here.error("E_DOMAIN", "port annotations require named domains")
        if sum(self.readable[n] == "clock" for n in d.inputs) > 1:
            self.here.error("E_DOMAIN", "multiple clock inputs require named domains")
        if self.eat("sync"):
            self.domain = "default"
            domain = self.domain_spec()
            d.domains[self.domain] = domain
            for name, kind in (d.inputs | d.outputs).items():
                if kind not in ("clock", "reset") and name != domain.reset:
                    d.owners[name] = self.domain
            self.need("{")
        elif self.eat("latch"):
            at = self.here
            high = self.polarity()
            gate = self.control(("bit", "clock"))
            d.latch = Latch(gate, high, at)
            self.need("{")

    def domain_declarations(self):
        d = self.design
        while self.eat("domain"):
            name = self.name(declare=True)
            self.need("=")
            spec = self.domain_spec()
            for old in d.domains.values():
                if not spec.reset or spec.reset != old.reset:
                    continue
                if not (spec.async_sync and old.async_sync):
                    spec.at.error("E_RESET", "a synchronous reset belongs to one domain")
                if spec.active_high != old.active_high or spec == old:
                    spec.at.error("E_RESET", "inconsistent polarity or duplicate release chain")
            d.domains[name] = spec
        for name, at in self.locations.items():
            if name not in d.inputs and name not in d.outputs:
                continue
            if name in d.inputs and self.readable[name] in ("clock", "reset"):
                continue
            owner = d.owners.get(name)
            if owner == "async" and name in d.inputs and self.readable[name] == "bit":
                continue
            if owner not in d.domains:
                at.error("E_DOMAIN", f"expected @{list(d.domains)}, got {owner}")

    def polarity(self):
        high = self.eat("high")
        if not high:
            self.need("low")
        return high

    def domain_spec(self):
        at = self.here
        if at.text not in ("rising", "falling", "both"):
            at.error("E_CLOCK", "expected rising, falling or both")
        self.index += 1
        clock = self.control(("clock",))
        self.need("reset")
        if self.named and self.eat("none"):
            return Domain(clock, at.text, None, True, at)
        async_sync = self.named and self.eat("async_sync")
        if async_sync and at.text == "both":
            at.error("E_RESET", "synchronized release requires one active edge")
        if self.named and not async_sync:
            self.need("sync")
        high = self.polarity()
        reset = self.control(("reset",) if self.named else ("bit", "reset"))
        return Domain(clock, at.text, reset, high, at, async_sync)

    def control(self, kinds):
        self.need("(")
        at = self.here
        name = self.name()
        if name not in self.design.inputs or self.readable[name] not in kinds:
            at.error("E_CLOCK", f"expected {' or '.join(kinds)} input")
        self.need(")")
        return name

    def declare_reg(self):
        if self.domain is None:
            self.here.error("E_CLOCK", "register requires a sync block")
        name = self.name(declare=True)
        self.need(":")
        self.reg_types[name] = self.kind()
        self.design.owners[name] = self.domain
        return name

    def init_reg(self, name):
        at = self.here
        kind = self.reg_types[name]
        self.design.initial[name] = fit(Integer(self.constant(), at), kind, at)
        self.readable[name] = kind

    def registers(self):
        while self.eat("reg"):
            name = self.declare_reg()
            if self.design.domains[self.domain].reset is None:
                if self.here.text == "=":
                    self.here.error("E_RESET", "reset none forbids a reset value")
                self.readable[name] = self.reg_types[name]
            else:
                self.need("=")
                self.init_reg(name)

    def synchronizers(self):
        while self.eat("sync_level"):
            if self.design.domains[self.domain].edge == "both":
                self.here.error("E_CDC", "sync_level requires one destination edge")
            name = self.name(declare=True)
            self.need("=")
            self.levels[name] = self.here
            self.name()
            self.design.owners[name] = self.domain
            self.readable[name] = "bit"

    def resolve_levels(self):
        # Resolve after all blocks so crossing legality is independent of block order.
        d = self.design
        seen = set()
        for name, at in self.levels.items():
            src, dst = d.owners.get(at.text), d.owners[name]
            if src == dst or (src != "async" and d.registers.get(at.text) != "bit"):
                at.error("E_CDC", "sync_level requires a foreign bit register or @async bit input")
            if (at.text, dst) in seen:
                at.error("E_CDC", "reuse the synchronized value in this destination")
            seen.add((at.text, dst))
        for name, at in self.levels.items():
            d.sync_level(name, at)

    def bindings(self):
        while self.here.text in ("let", "inst"):
            if self.eat("inst"):
                parse_instance(self)
                continue
            self.need("let")
            at = self.here
            name = self.name(declare=True)
            self.need("=")
            value = self.expr()
            if not isinstance(value, Expr):
                at.error("E_TYPE", "use const for an elaboration integer")
            if self.domain is not None:
                self.design.owners[name] = self.domain
            self.design.wires[name] = value
            self.readable[name] = value.kind

    def assign(self, dest, types, operator):
        at = self.here
        name = self.name()
        if name not in types:
            at.error("E_TARGET", f"expected one of {list(types)}")
        self.check_owner(at, name)
        if name in dest:
            at.error("E_DUP", f"duplicate assignment to {name}")
        self.need(operator)
        dest[name] = self.typed(types[name])

    def finish(self):
        d = self.design
        for targets, driven in [(self.reg_types, d.updates), (self.out_types, d.drives)]:
            missing = targets.keys() - driven.keys()
            if missing:
                self.here.error("E_MISSING", f"missing definition for {sorted(missing)}")
        if self.domain is not None or d.latch:
            self.need("}")
        self.need("}")
        self.need("<end>")
        verify(d)
        return d
