from functools import partial
from pathlib import Path

from ...n4a.hardware.runner import run
from ..audit import audit
from ..system import prepare
from .structure import inspect

PROFILES = ("poll", "irq", "poll_retry", "irq_retry")


def setup(profile):
    def checked(work, compiler):
        case = prepare(work, profile, compiler=compiler)
        audit(case)
        return case.ports, case.args, case.graph

    return checked, partial(inspect, profile=profile)


if __name__ == "__main__":
    run(PROFILES, setup, Path(__file__).with_name("results.json"))
