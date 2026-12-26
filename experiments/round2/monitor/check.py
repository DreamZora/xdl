"""A named single-clock stream, independently of the workload's unit of progress."""
from collections import Counter
from dataclasses import dataclass

from ...round1.monitor.cases import edges
from ...round1.monitor.properties import Event, Hold, require_coverage
from .progress import Progress


@dataclass(frozen=True)
class Binding:
    name: str
    payload: tuple
    last: str
    unit: str
    bound: int
    policy: object
    finished: str | None = None


def pins(actual, expected):
    """The full contract also checks invalid payloads and internal observation pins."""
    for edge, ref in edges(actual, expected):
        for phase in ("before", "after"):
            if phase == "before" and edge.sample == 1:
                continue
            if getattr(ref, phase) == getattr(edge, phase):
                continue
            for field, value in getattr(ref, phase).items():
                edge.check("pin", phase, field, value)


def named(binding, actual, expected):
    events = [Event(binding.name, phase, "valid_out",
                    tuple((phase, name) for name in binding.payload))
              for phase in ("before", "after")]
    hold = Hold("valid_out", "ready_out", binding.payload)
    score = Progress(binding.bound)
    counts = Counter(accepted=0, transfers=0, stalls=0, terminal=0, resets=0,
                     stalled_last=0, held_cancelled=0)
    completed = False
    for edge, ref in edges(actual, expected):
        p = edge.pins
        if p["rst"]:
            counts["held_cancelled"] += int(bool(hold.saved))
            counts["resets"] += 1
            hold.step(edge, True)
            score.cancel()
            completed = False
            account = binding.policy()
            edge.check("cancel", "after", "valid_out", 0)
            if binding.finished:
                edge.check("cancel", "after", binding.finished, 0)
            continue
        for event in events:
            phase = event.phase
            edge.check("ready", phase, "ready_in", ref.read(phase, "ready_in"))
            if phase == "after":
                counts["stalls"] += hold.step(edge, False)
            event.compare(edge, ref)
        take = p["valid_in"] and edge.before["ready_in"]
        give = p["ready_out"] and edge.before["valid_out"]
        last = edge.before["valid_out"] and edge.before[binding.last]
        counts["accepted"] += take
        counts["transfers"] += give
        counts["terminal"] += int(give and last)
        counts["stalled_last"] += int(last and not p["ready_out"])
        if binding.finished:
            edge.check("completed", "before", binding.finished, int(completed))
            completed = completed or (give and last)
            edge.check("completed", "after", binding.finished, int(completed))
        credit, debit, premise = account(edge, ref, take, give)
        score.step(edge.sample, credit, debit, premise and p["ready_out"])
    require_coverage({k: counts[k] for k in ("accepted", "transfers", "stalls", "terminal")})
    return dict(counts, unit=binding.unit, progress=score.report())
