"""Translate the independent oracle to clock levels and check each CLI reply."""

import json

from ...stage6a.oracle import _check, _unique_object
from ..storage.rtl import bits


def stimuli(rows, falling=False):
    return "".join(json.dumps(dict(inputs=dict(row["inputs"], clk=clk))) + "\n"
                   for row in rows for clk in (int(falling), int(not falling)))


def samples(rows):
    return "".join(json.dumps(dict(inputs=row["inputs"])) + "\n" for row in rows)


def project(pins, widths):
    """Project only fully known values to numbers, exactly like default --events."""
    if pins is None:
        return None
    return {name: item["value"] if item["known"] == (1 << widths[name]) - 1 else None
            for name, item in pins.items()}


def validate(outputs, widths, detailed):
    if not isinstance(outputs, dict) or outputs.keys() != widths.keys():
        raise ValueError(f"expected ports {list(widths)}, got {outputs!r}")
    for name, width in widths.items():
        pin = outputs[name]
        if detailed:
            if (not isinstance(pin, dict) or pin.keys() != {"value", "known"}
                    or any(type(v) is not int for v in pin.values())):
                raise ValueError(f"invalid masked word for {name}: {pin}")
            bits(pin, width)  # also requires canonical zeros at unknown positions
        elif pin is not None and (type(pin) is not int or not 0 <= pin < 1 << width):
            raise ValueError(f"expected {width} bits or null for {name}: {pin}")


def compare(rows, widths, stdout, detailed=True):
    """Return the first DUT difference. An invalid trace never counts as a fault hit."""
    lines = stdout.splitlines()
    count = 2 * len(rows)
    if not count or len(lines) != count + 1:
        raise ValueError(f"expected {count} events and completion, got {len(lines)} lines")
    _check(lines[-1], dict(engine="interpreter", events=count, checked=0, status="ok"), "completion")
    first = None
    for j, line in enumerate(lines[:-1]):
        record = json.loads(line, object_pairs_hook=_unique_object)
        if (not isinstance(record, dict) or record.keys() != {"event", "after"}
                or type(record["event"]) is not int or record["event"] != j + 1):
            raise ValueError(f"bad event {j+1}: {record}")
        outputs = record["after"]
        validate(outputs, widths, detailed)
        phase = ("before", "after")[j % 2]
        expected = rows[j // 2][phase]
        if expected is None or first:
            continue
        if not detailed:
            expected = project(expected, widths)
        for name, width in widths.items():
            if expected[name] != outputs[name]:
                want, got = expected[name], outputs[name]
                if detailed:
                    want, got = bits(want, width), bits(got, width)
                first = (j // 2 + 1, phase, name, want, got)
                break
    return first


def implicit(rows, widths, stdout, *, prefix=False):
    lines = stdout.splitlines()
    if len(lines) != len(rows) + int(not prefix):
        raise ValueError(f"bad sample count with {len(rows)} expected rows")
    for i, row in enumerate(rows, 1):
        before = project(row["before"], widths) if i != 1 else None
        after = project(row["after"], widths)
        if None in after.values() or (before and None in before.values()):
            raise ValueError(f"sample {i} contains unknown bits in the implicit-edge prefix")
        _check(lines[i-1], dict(sample=i, before=before, after=after), f"sample {i}")
    if not prefix:
        _check(lines[-1], dict(engine="interpreter", samples=len(rows), checked=0, status="ok"),
               "completion")
