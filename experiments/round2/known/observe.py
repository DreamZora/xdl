"""Diagnostic prototype. Unknown bits are neither zeros nor don't-cares."""

import json

from ...stage6a.oracle import _check, _unique_object


def validate(outputs, widths, detailed):
    if not isinstance(outputs, dict) or outputs.keys() != widths.keys():
        raise ValueError("different output interface")
    for name, width in widths.items():
        item = outputs[name]
        if detailed:
            if (not isinstance(item, dict) or item.keys() != {"value", "known"}
                    or any(type(x) is not int for x in item.values())
                    or not 0 <= item["value"] <= item["known"] < 1 << width
                    or item["value"] & ~item["known"]):
                raise ValueError(f"{name}: invalid {width}-bit masked value {item!r}")
        elif item is not None and (type(item) is not int or not 0 <= item < 1 << width):
            raise ValueError(f"{name}: invalid {width}-bit number {item!r}")


def references(rows, widths):
    """Allow one unscored low event before reset. A missing pin is never a wildcard."""
    if not rows or not widths or any(type(w) is not int or w < 1 for w in widths.values()):
        raise ValueError("expected nonempty trace and positive widths")
    ref = []
    for row in rows:
        for phase in ("before", "after"):
            pins = row[phase]
            if pins is None and not ref:
                ref.append(None)
                continue
            validate(pins, widths, True)
            ref.append(pins)
    return ref


def project(word, width):
    return word["value"] if word["known"] == (1 << width) - 1 else None


def difference(want, got, width, detailed):
    """Report three disjoint masks in pin-local bit coordinates."""
    if not detailed:
        expected = project(want, width)
        return None if expected == got else dict(expected=expected, actual=got)
    if want == got:
        return None
    w, g = want["known"], got["known"]
    return dict(expected=want, actual=got, lost=w & ~g, gained=g & ~w,
                changed=(want["value"] ^ got["value"]) & w & g)


def observe(payload, ref, widths, detailed):
    """Read a complete --events reply. Reject malformed tails even after a mismatch."""
    lines = payload.splitlines()
    if len(lines) != len(ref) + 1 or not ref:
        raise ValueError("wrong event count")
    _check(lines.pop(), dict(engine="interpreter", events=len(ref), checked=0, status="ok"),
           "completion")
    first = None
    for event, (line, expected) in enumerate(zip(lines, ref, strict=True), 1):
        row = json.loads(line, object_pairs_hook=_unique_object)
        if (not isinstance(row, dict) or row.keys() != {"event", "after"}
                or type(row["event"]) is not int or row["event"] != event):
            raise ValueError(f"invalid event {event}")
        validate(row["after"], widths, detailed)
        if expected is None or first:
            continue
        for name, width in widths.items():
            diff = difference(expected[name], row["after"][name], width, detailed)
            if diff:
                first = dict(event=event, sample=(event + 1) // 2,
                             phase="before" if event % 2 else "after", pin=name, **diff)
                break
    return first
