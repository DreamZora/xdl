"""Stateful crossings with an explicit ready/valid endpoint in each domain."""

from dataclasses import dataclass

from .ir import Expr, Token


@dataclass
class Channel:
    at: Token
    mode: str
    source: str
    destination: str
    offer: Expr | None = None
    accept: Expr | None = None

    def outputs(self):
        yield "ready", "bit", self.source
        yield "valid", "bit", self.destination

    def operands(self):
        return (self.offer, self.accept)

    def check(self, domains, code):
        src, dst = domains.get(self.source), domains.get(self.destination)
        if not src or not dst or src.clock == dst.clock:
            self.at.error(code, "expected two declared domains on distinct clocks")
        if (not src.async_sync or not dst.async_sync or src.reset != dst.reset or
                src.active_high != dst.active_high):
            self.at.error(code, "both endpoints require the same async_sync reset and polarity")
        if self.mode != "event_bridge":
            self.at.error(code, f"unsupported channel {self.mode}")


def declarations(p):
    while p.eat("channel"):
        at = p.here
        name = p.name(declare=True)
        p.need(":")
        mode = p.need("event_bridge")
        p.need("from")
        src = p.name()
        p.need("to")
        dst = p.name()
        ch = Channel(at, mode.text, src, dst)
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
        else:
            ch.accept = p.typed("bit")
        p.need(")")
