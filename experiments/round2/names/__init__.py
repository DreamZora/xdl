"""Round-two F17 probe. No mutation of the shared parser or its keyword set."""
from dataclasses import dataclass
import re

from ...syntax.frontend import body, compile_source
from ...syntax.parser import IDENT, KEYWORDS, Parser

CONTEXT = frozenset(("channel", "send", "accept"))
REDUCED = CONTEXT | {"event_bridge", "async_fifo", "from", "to"}


class Probe(Parser):
    """Only change name slots. The prototype still parses complete CDC statements."""

    def __init__(self, text, policy):
        super().__init__(text, path="top")
        if policy not in ("strict", "context", "reduced"):
            raise ValueError("unknown name policy")
        self.policy = policy
        self.syntax = set()

    def eat(self, text):
        at = self.here
        if not super().eat(text):
            return False
        if text in REDUCED:
            self.syntax.add(at)
        return True

    def name(self, declare=False):
        at = self.here
        previous = self.tokens[self.index - 1].text
        data = (previous == "in" and self.index + 2 < len(self.tokens)
                and self.tokens[self.index + 2].text in ("bit", "uint"))
        local = declare and (previous == "let" or data) and at.text in CONTEXT
        if not ((self.policy == "context" and local)
                or (self.policy == "reduced" and at.text in REDUCED)):
            return super().name(declare)
        if declare:
            if at.text in self.locations:
                at.error("E_DUP", f"duplicate declaration of {at.text}")
            self.locations[at.text] = at
        self.index += 1
        return at.text


def parse(text, policy="strict", libs=()):
    """An isolated module or one level of unparameterized, checked leaves."""
    p = Probe(text, policy)
    p.header({})
    signatures = [compile_source(lib).signature() for lib in libs]
    leaves = {s.name: s for s in signatures}
    if len(leaves) != len(signatures) or p.design.name in leaves:
        raise ValueError("ambiguous module scope")
    frame = body(p)
    signature = None
    while True:
        try:
            _, child, params, site = frame.send(signature)
        except StopIteration:
            return p
        if params or child not in leaves or leaves[child].params:
            site.error("E_MODULE", "expected a checked, unparameterized leaf")
        signature = leaves[child]


@dataclass(frozen=True)
class Proposal:
    module: str
    kind: str
    word: str
    suggested: str
    spans: tuple[tuple[int, int, int], ...]
    repaired: str


def propose(text, word, *, libs=(), preferred=None, isolated=False):
    """Return an in-memory suggestion for a single checked value binding."""
    if word not in REDUCED:
        raise ValueError("outside the channel keyword experiment")
    p = parse(text, "reduced", libs)
    d = p.design
    if word in d.wires:
        kind = "local"
    elif word in d.inputs and d.inputs[word] not in ("clock", "reset"):
        if not isolated:
            raise ValueError("public input requires caller and interface review")
        kind = "isolated_input"
    else:
        raise ValueError("expected a local binding or isolated data input")
    sites = {d.locations[word]}
    sites.update(node.at for node in d.nodes() if node.op == "ref" and node.value == word)
    if sites != {t for t in p.tokens if t.text == word and t not in p.syntax}:
        raise ValueError("unresolved use or another scope")
    used = KEYWORDS | {t.text for t in p.tokens}
    if preferred is None:
        base = preferred = word + "_data"
        n = 0
        while preferred in used:
            n += 1
            preferred = f"{base}_{n}"
    if not IDENT.fullmatch(preferred) or preferred in used:
        raise ValueError("invalid, reserved or occupied replacement")
    spans = tuple(sorted((t.line, t.column, t.column + len(word)) for t in sites))
    lines = text.split("\n")
    for row, start, end in reversed(spans):
        line = lines[row - 1]
        if line[start - 1:end - 1] != word:
            raise ValueError("stale source position")
        lines[row - 1] = line[:start - 1] + preferred + line[end - 1:]
    repaired = "\n".join(lines)
    parsed = parse(repaired, "strict", libs)
    if sorted(t.text for t in parsed.syntax) != sorted(t.text for t in p.syntax):
        raise ValueError("changed channel syntax")
    return Proposal(d.name, kind, word, preferred, spans, repaired)


def explain(text, diagnostic, *, libs=(), isolated=False):
    """Derive the suggestion from the actual Rust diagnostic, never a text search."""
    match = re.fullmatch(
        r".+:(\d+):(\d+): E_NAME: expected an identifier, got (\w+) "
        r"\(end column (\d+)\)", diagnostic)
    if not match:
        raise ValueError("not a supported identifier diagnostic")
    line, column, name, end = match.groups()
    result = propose(text, name, libs=libs, isolated=isolated)
    if (int(line), int(column), int(end)) != result.spans[0]:
        raise ValueError("diagnostic does not point to the declaration")
    return result
