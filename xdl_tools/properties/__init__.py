"""Bounded response obligations on public XDL pins, sampled before a rising edge."""
from dataclasses import dataclass
import json

from ..trace import Graph
from ..verify.formal import interface, run
from ..verify.trials import simulate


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
        top = interface(command)
        if not top.clock or top.reset != self.reset:
            raise ValueError("expected a single rising clock and the specified synchronous reset")
        data = top.data | top.outputs
        pins = (*self.trigger, self.response)
        if self.enable is not None:
            pins += (self.enable,)
        for pin in pins:
            if pin == self.reset or data.get(pin) != 1:
                raise ValueError(f"expected a one-bit data pin, got {pin!r}")
        return top

    def check(self, frames):
        """Evaluate known-bit Frame objects from xdl_tools.verify.trials.simulate."""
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


def replay(command, rule, inputs):
    """Recheck the actual pin trace; attach static driver candidates on failure."""
    top = rule.bind(command)
    result = rule.check(simulate(command, top, inputs))
    first = result["first"]
    if first:
        graph = Graph(json.loads(run([*command, "--emit", "ir"])))
        result["trace"] = graph.trace(first["signal"], first["sample"], "before",
                                      expected=1, actual=0, edge="rising")
    return result
