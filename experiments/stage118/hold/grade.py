"""Compare interpreter pins and first-error data with the independent models."""

from xumi_tools.verify.formal import interface
from xumi_tools.verify.trials import simulate

from .edit import explicit, property
from .oracle import PRINTS, expected, print_jobs


def equal(context, actual, wanted):
    if actual != wanted:
        raise ValueError(f"{context}: expected {wanted}, got {actual}")


def check_pins(command, rows):
    inputs = [row[0] for row in rows]
    frames = simulate(command, interface(command), inputs)
    for frame, row in zip(frames, rows, strict=True):
        equal((command, frame.step, "before"), frame.before, row[1] if frame.step > 1 else None)
        equal((command, frame.step, "after"), frame.after, row[2])
    return inputs


def score(case, result, gold):
    for key, wanted in gold.items():
        value = result[key]
        if key == "first" and wanted and value:
            value = {k: value[k] for k in wanted}
        equal((case, key), value, wanted)


def paired(command, monitors):
    report = {}
    for name, sequence in PRINTS.items():
        rows = list(print_jobs(sequence))
        inputs = check_pins(command, rows)
        gold = expected(rows, printing=True)
        old = explicit.monitor(command, inputs)
        score((name, "starting rules"), property.monitor(command, inputs), old)
        for monitor in monitors:
            result = monitor(command, [dict(row[0]) for row in rows])
            score((name, monitor.__module__), result, gold)
        report[name] = dict(expected=gold, required_edit=old != gold)
    return report
