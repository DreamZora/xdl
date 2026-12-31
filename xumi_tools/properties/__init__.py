"""Checks over public Xumi pins sampled immediately before each rising edge."""
from dataclasses import dataclass
import json

from ..trace import Graph
from ..verify.formal import run
from ..verify.trials import simulate
from .history import AssertPin, Cover, Ordered, Past, Stable, bind

__all__ = ["AssertPin", "Cover", "Ordered", "Past", "Response", "Stable", "replay"]


@dataclass(frozen=True)
class Response:
    """A trigger requires a high response in one of the next 'within' samples.

    A tuple of trigger pins is a conjunction. A low enable drops outstanding
    obligations and suppresses new ones; it does not pause the deadline.
    """
    trigger: str | tuple[str, ...]
    response: str
    within: int
    reset: str = "rst"
    enable: str | None = None

    def __post_init__(self):
        if type(self.within) is not int or self.within < 1:
            raise ValueError("within must be a positive number of cycles")
        if isinstance(self.trigger, str):
            object.__setattr__(self, "trigger", (self.trigger,))
        if not isinstance(self.trigger, tuple) or not self.trigger:
            raise ValueError("expected at least one trigger pin")

    def bind(self, command):
        bits = (*self.trigger, self.response)
        if self.enable is not None:
            bits += (self.enable,)
        return bind(command, self.reset, bits=bits)

    def check(self, frames):
        """Evaluate known-bit Frame objects from xumi_tools.verify.trials.simulate."""
        pending = []
        triggered = fulfilled = cancelled = dropped = 0
        first = None
        for frame in frames:
            if frame.inputs[self.reset]:
                cancelled += len(pending)
                pending.clear()
                continue
            pins = frame.inputs | frame.before
            if self.enable and not pins[self.enable]:
                dropped += len(pending)
                pending.clear()
                continue
            if pins[self.response]:
                fulfilled += len(pending)
                pending.clear()
            elif pending and frame.step - pending[0] >= self.within:
                first = dict(triggered_at=pending[0], sample=frame.step, phase="before",
                             signal=self.response, expected=1, actual=0)
                break
            if all(pins[key] for key in self.trigger):
                triggered += 1
                pending.append(frame.step)
        if first:
            status = "counterexample"
        elif pending:
            status = "pending"
        elif not triggered:
            status = "not_triggered"
        elif not fulfilled:
            status = "unobserved"
        else:
            status = "sampled"
        return dict(status=status, first=first, triggered=triggered, fulfilled=fulfilled,
                    cancelled=cancelled, premise_lost=dropped, pending=pending)


def replay(command, rule, inputs, *, probes=(), reset="rst"):
    """Recheck the actual pin trace; attach static driver candidates on failure."""
    if rule is None and not probes:
        raise ValueError("expected a property or an internal probe")
    top = rule.bind(command) if rule is not None else bind(command, reset)
    frames = simulate(command, top, inputs)
    result = rule.check(frames) if rule is not None else dict(status="observed", first=None)
    first = result["first"]
    if first:
        graph = Graph(json.loads(run([*command, "--emit", "ir"])))
        # Unexpected or missing transfers do not have two data values to compare.
        diff = {}
        if first["expected"] is not None and first["actual"] is not None:
            diff = {k: first[k] for k in ("expected", "actual")}
        result["trace"] = graph.trace(first["signal"], first["sample"], "before",
                                      edge="rising", **diff)
    if probes:
        from .probe import probe
        result["probes"] = probe(command, top, frames, probes)
    return result
