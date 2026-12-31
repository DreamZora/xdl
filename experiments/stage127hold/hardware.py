"""Check physical outputs at a fixed pathname, then replay generic synthesis."""
from subprocess import check_output

from experiments.constant_math.hold.fixtures import Case
from experiments.constant_math.hold.hardware import FORMATS, hardware
from experiments.stage39c import require

from .oracle import SEAT, THERMAL, seat_trace, thermal


def outputs(xumi, path, text):
    path.write_text(text)
    return {fmt: check_output([xumi, path.name, "--emit", fmt], cwd=path.parent)
            for fmt in ("ir", *FORMATS)}


def monitored(xumi, path, plain, annotated):
    reference = outputs(xumi, path, plain)
    generated = outputs(xumi, path, annotated)
    for fmt in reference:
        require(reference[fmt] == generated[fmt], f"{path.name} {fmt} changed")


def pins(name, inputs, frames, widths, outputs):
    rows = []
    for v, frame in zip(inputs, frames, strict=True):
        row = dict(inputs=v, expect=frame["after"])
        if frame["before"] is not None:
            row["before"] = frame["before"]
        rows.append(row)
    return Case(name, {}, {}, widths, outputs, {}, rows)


def thermal_trace(inputs):
    lamp = 0
    for row, v in enumerate(inputs, 1):
        hot = int(v["temperature"] > 40)
        before = dict(hot=hot, lamp=lamp) if row > 1 else None
        if v["service"] or v["rst"]:
            lamp = 0
        elif v["enabled"]:
            lamp = v["breaker"]
        yield dict(sample=row, before=before, after=dict(hot=hot, lamp=lamp))


def synthesize(xumi, path):
    if path.stem == "reservations":
        vs = [v for rows, *_ in SEAT.values() for v in rows]
        case = pins(path.stem, vs, seat_trace(vs),
                    dict(rst_n=1, run=1, flush=1, linked=1, authorized=1, book=1, tag=6, arrive=1),
                    dict(accepted=1, offered=1, checked_in=1, ticket=6))
        ff = 7
    else:
        vs = [v for symbols, *_ in THERMAL.values() for v in thermal(symbols)]
        case = pins(path.stem, vs, thermal_trace(vs),
                    dict(rst=1, enabled=1, service=1, temperature=6, armed=1, breaker=1),
                    dict(hot=1, lamp=1))
        ff = 1
    report = {}
    for fmt in FORMATS:
        _, stats = hardware(path.parent, [xumi, path.name], case, fmt)
        require(stats["ff"] == ff, f"{path.name} {fmt} changed state: {stats}")
        report[fmt] = stats
    return dict(rows=len(vs), formats=report)
