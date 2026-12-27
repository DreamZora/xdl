"""Python scoreboards use integers, a queue and sets of alarms, respectively."""

from dataclasses import dataclass
from typing import Callable


@dataclass(frozen=True)
class Case:
    source: str
    original: str
    mutation: str
    reference: Callable
    monitor: Callable
    events: Callable


def add(inputs):
    for x in inputs:
        total = x["a"] + x["b"] + x["cin"]
        yield None, dict(carry=total // 256, sum_out=total % 256)


def check_add(previous, frame):
    x, y = frame.inputs, frame.after
    return x["cin"], y["sum_out"] + 256 * y["carry"] == x["a"] + x["b"] + 1


def add_bins(frame):
    x = frame.inputs
    return dict(cin_zero=not x["cin"], cin_one=x["cin"], carry=frame.after["carry"],
                cin_causes_carry=x["cin"] and x["a"] + x["b"] == 255 and frame.after["carry"])


def elastic(inputs):
    queue = []

    def observe(ready):
        return dict(ready_in=int(not queue or ready), valid_out=int(bool(queue)),
                    data_out=queue[0] if queue else 0)

    for i, x in enumerate(inputs):
        ready = x["ready_out"]
        before = observe(ready) if i else None
        if x["rst"]:
            queue.clear()
        else:
            if queue and ready:
                queue.pop()
            if not queue and x["valid_in"]:
                queue.append(x["data_in"])
        yield before, observe(ready)


def check_elastic(previous, frame):
    if previous.inputs["rst"] or previous.inputs["ready_out"]:
        return False, True
    old, new = previous.before, frame.before
    return old["valid_out"], new["valid_out"] and new["data_out"] == old["data_out"]


def elastic_bins(frame):
    x = frame.inputs
    full = frame.before is not None and frame.before["valid_out"]
    occupied = full and not x["rst"]
    return dict(fill=not full and not x["rst"] and x["valid_in"],
                stall=occupied and not x["ready_out"],
                replace=occupied and x["ready_out"] and x["valid_in"],
                drain=occupied and x["ready_out"] and not x["valid_in"],
                reset_occupied=full and x["rst"])


def alarm(inputs):
    groups = {"power": set(), "thermal": set()}

    def observe():
        return {k + "_pending": sum(bits) for k, bits in groups.items()}

    for i, x in enumerate(inputs):
        before = observe() if i else None
        for name, pending in groups.items():
            if x["rst"]:
                pending.clear()
                continue
            for bit in [1, 2, 4, 8]:
                if x["ack_" + name] & bit:
                    pending.discard(bit)
                if x[name] & bit:
                    pending.add(bit)
        yield before, observe()


def check_alarm(previous, frame):
    x = previous.inputs
    if x["rst"]:
        return False, True
    mask = previous.before["power_pending"] & x["ack_power"]
    return bool(mask), not ((x["power"] ^ frame.before["power_pending"]) & mask)


def alarm_bins(frame):
    x, active = frame.inputs, not frame.inputs["rst"]
    return dict(raise_and_ack=active and x["power"] & x["ack_power"],
                clear=active and frame.before["power_pending"] & x["ack_power"] & ~x["power"],
                separate=active and x["ack_power"] != x["ack_thermal"],
                both=active and x["power"] and x["thermal"])


CASES = {
    "Adder": Case("examples/adder/next.xdl", "cin ? wide +% 1 : wide", "wide",
                  add, check_add, add_bins),
    "Elastic": Case("examples/elastic/next.xdl", "(ready & valid_in) ?", "valid_in ?",
                    elastic, check_elastic, elastic_bins),
    "AlarmPanel": Case("examples/imports/AlarmPanel.xdl", "ack = ack_power", "ack = ack_thermal",
                       alarm, check_alarm, alarm_bins),
}
