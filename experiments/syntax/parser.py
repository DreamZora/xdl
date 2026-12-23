"""Shared expression parser and declaration checks for the XDL comparison."""

import re

from .design import Design
from .names import sv_id
from .values import Token, Wire, binary, builtin, fit, mux, natural, width

IDENT = re.compile(r"[A-Za-z_][A-Za-z_0-9]*")
LEX = re.compile(
    rf"//[^\n]*|{IDENT.pattern}|[0-9]+(?:_[0-9]+)*|[+-]%|\+&|<-|[=!<>]=|\S"
)
KEYWORDS = set("""
module in out pos const sync rising reset high reg let state step if else
comb emit next drive clock bit uint bits exact_div bit_at slice cat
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
            if match[0].startswith("//"):
                break
            tokens.append(Token(match[0], line_no, match.start() + 1))
    tokens.append(Token("<end>", line_no, len(line) + 1))
    return tokens


class Parser:
    def __init__(self, text):
        self.tokens = tokenize(text)
        self.index = 0
        self.names = set()
        self.env = {}  # Only parameters, constants, inputs, registers and earlier lets are readable.
        self.out_types = {}
        self.reg_types = {}
        self.params = {}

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
            if name in self.names:
                at.error("E_DUP", f"duplicate declaration of {name}")
            self.names.add(name)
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
            return Wire("bit", f"(!{arg.sv})")
        if at.text[0].isdigit():
            self.index += 1
            return int(at.text)
        if not IDENT.fullmatch(at.text):
            at.error("E_SYNTAX", "expected an expression")
        self.index += 1
        if self.eat("("):
            args = [self.expr()]
            while self.eat(","):
                args.append(self.expr())
            self.need(")")
            return builtin(at, args)
        if at.text not in self.env:
            at.error("E_NAME", f"unknown or unreadable value {at.text}")
        value = self.env[at.text]
        if isinstance(value, Wire) and value.kind == "clock":
            at.error("E_CLOCK", "clock used as data")
        return value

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
        self.need("module")
        self.design = d = Design(self.name())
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
                self.params[name] = self.env[name] = value
                if not self.eat(","):
                    break
            self.need("]")
        extra = overrides.keys() - self.params.keys()
        if extra:
            self.here.error("E_PARAM", f"unknown parameters {sorted(extra)}")

        self.need("(")
        while True:
            is_input = self.eat("in")
            if not is_input:
                self.need("out")
            name = self.name(declare=True)
            self.need(":")
            kind = "clock" if is_input and self.eat("clock") else self.kind()
            if is_input:
                d.inputs[name] = width(kind)
                self.env[name] = Wire(kind, sv_id(name))
            else:
                d.outputs[name] = width(kind)
                self.out_types[name] = kind
            if not self.eat(","):
                break
        self.need(")")
        self.need("{")
        while self.eat("const"):
            name = self.name(declare=True)
            self.need("=")
            self.env[name] = self.constant()
        if self.eat("sync"):
            d.clock = self.control("rising", "clock")
            self.need("reset")
            d.reset = self.control("high", "bit")
            self.need("{")

    def control(self, keyword, kind):
        self.need(keyword)
        self.need("(")
        at = self.here
        name = self.name()
        if name not in self.design.inputs or self.env[name].kind != kind:
            at.error("E_CLOCK", f"expected {kind} input")
        self.need(")")
        return name

    def declare_reg(self):
        if not self.design.clock:
            self.here.error("E_CLOCK", "register requires a sync block")
        name = self.name(declare=True)
        self.need(":")
        self.reg_types[name] = self.kind()
        return name

    def init_reg(self, name):
        at = self.here
        kind = self.reg_types[name]
        self.design.initial[name] = fit(self.constant(), kind, at)
        self.env[name] = Wire(kind, sv_id(name))

    def registers(self):
        while self.eat("reg"):
            name = self.declare_reg()
            self.need("=")
            self.init_reg(name)

    def bindings(self):
        while self.eat("let"):
            at = self.here
            name = self.name(declare=True)
            self.need("=")
            value = self.expr()
            if not isinstance(value, Wire):
                at.error("E_TYPE", "use const for an elaboration integer")
            self.design.wires[name] = value
            self.env[name] = Wire(value.kind, sv_id(name))

    def assign(self, dest, types, operator):
        at = self.here
        name = self.name()
        if name not in types:
            at.error("E_TARGET", f"expected one of {list(types)}")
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
        if d.clock:
            self.need("}")
        self.need("}")
        self.need("<end>")
        return d
