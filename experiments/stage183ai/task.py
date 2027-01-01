"""Common contracts for independently authored synchronous tests."""
from dataclasses import dataclass, field
from typing import Callable


@dataclass(frozen=True)
class Task:
    name: str
    kind: str
    prompt: str
    inputs: dict[str, int]  # Non-clock pins, including synchronous high rst.
    outputs: dict[str, int]
    start: dict[str, str]  # Includes top.xum, plus any other editable modules.
    solution: dict[str, str]
    mutant: dict[str, str]
    vectors: Callable[[int], list[dict]]  # 0 = public; 1 and 2 = hidden.
    max_state: int  # Sum of the logical register bits of all instances.
    wiring: dict[str, tuple[str, int, str | tuple]] = field(default_factory=dict)
    target: dict[str, str] = field(default_factory=dict)  # Explicit, read-only project data.
    typed: bool = False
    feedback: bool = False


def rows(stimuli, initial, observe, advance):
    """A clock edge observes current inputs with the old and updated state."""
    state = initial
    result = []
    for pins in stimuli:
        row = {"inputs": pins}
        if result:
            row["before"] = observe(state, pins)
        state = initial if pins["rst"] else advance(state, pins)
        row["expect"] = observe(state, pins)
        result.append(row)
    return result
