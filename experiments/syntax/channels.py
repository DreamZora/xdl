"""Stateful crossings with an explicit ready/valid endpoint in each domain."""

from dataclasses import dataclass

from .ir import Expr, Token


@dataclass
class Channel:
    at: Token
    mode: str
    source: str
    destination: str
    width: int | None = None
    depth: int = 1
    offer: Expr | None = None
    payload: Expr | None = None
    accept: Expr | None = None

    def outputs(self):
        yield "ready", "bit", self.source
        yield "valid", "bit", self.destination
        if self.width is not None:
            yield "data", self.width, self.destination

    def operands(self):
        return (arg for arg in (self.offer, self.payload, self.accept) if arg is not None)

    def check(self, domains, code):
        src, dst = domains.get(self.source), domains.get(self.destination)
        if not src or not dst or src.clock == dst.clock:
            self.at.error(code, "expected two declared domains on distinct clocks")
        if (not src.async_sync or not dst.async_sync or src.reset != dst.reset or
                src.active_high != dst.active_high):
            self.at.error(code, "both endpoints require the same async_sync reset and polarity")
        if self.mode == "async_fifo":
            if type(self.width) is not int or self.width < 1:
                self.at.error(code, f"expected positive async_fifo width, got {self.width}")
            if type(self.depth) is not int or self.depth < 2 or self.depth & (self.depth - 1):
                self.at.error(code, f"expected power-of-two async_fifo depth >= 2, got {self.depth}")
        elif self.mode == "event_bridge":
            if self.width is not None or self.depth != 1:
                self.at.error(code, "event_bridge has one slot without payload")
        else:
            self.at.error(code, f"unsupported channel {self.mode}")


def declarations(p):
    while p.eat("channel"):
        at = p.here
        name = p.name(declare=True)
        p.need(":")
        mode = p.here
        width, depth = None, 1
        if p.eat("async_fifo"):
            p.need("[")
            width = p.constant()
            p.need(",")
            depth = p.constant()
            p.need("]")
        else:
            p.need("event_bridge")
        p.need("from")
        src = p.name()
        p.need("to")
        dst = p.name()
        ch = Channel(at, mode.text, src, dst, width, depth)
        ch.check(p.design.domains, "E_CHANNEL")
        p.design.channels[name] = ch
        for field, kind, domain in ch.outputs():
            key = f"{name}.{field}"
            p.readable[key] = kind
            p.design.owners[key] = domain


def endpoints(p):
    while p.here.text in ("send", "accept"):
        sending = p.eat("send")
        if not sending:
            p.need("accept")
        at = p.here
        name = p.name()
        ch = p.design.channels.get(name)
        if not ch:
            at.error("E_CHANNEL", f"unknown channel {name}")
        owner = ch.source if sending else ch.destination
        if owner != p.domain:
            at.error("E_CDC", f"expected channel endpoint in {owner}, got {p.domain}")
        if (ch.offer if sending else ch.accept) is not None:
            at.error("E_DUP", f"duplicate endpoint for {name} in {owner}")
        p.need("(")
        if sending:
            ch.offer = p.typed("bit")
            if ch.width is not None:
                p.need(",")
                ch.payload = p.typed(ch.width)
        else:
            ch.accept = p.typed("bit")
        p.need(")")
