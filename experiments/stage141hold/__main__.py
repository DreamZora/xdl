"""Independent clock and memory holdouts for the two native Xumi engines."""
import argparse
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from experiments.stage78lang.replay import require

from . import oracle
from .hardware import hardware

HERE = Path(__file__).resolve().parent
WIDTHS = {
    "meters": dict(a=5, old_a=5, b=9, old_b=9),
    "pages": dict(item=13, previous=13, writes=7),
}


def events(rows):
    """Present data at low level, then take a rising edge without changing data."""
    for row in rows:
        before = row.get("before", dict.fromkeys(row["expect"]))
        yield dict(inputs=dict(row["inputs"], clk=0), expect=before)
        yield dict(inputs=dict(row["inputs"], clk=1), expect=row["expect"])


def encode(records):
    return "".join(json.dumps(r, separators=(",", ":")) + "\n" for r in records)


def trace(rows, mode, engine, known=None):
    result = []
    for i, row in enumerate(rows, 1):
        data = row["expect"]
        if known:
            data = {pin: dict(value=v or 0, known=0 if v is None else (1 << known[pin])-1)
                    for pin, v in data.items()}
        if mode == "sim":
            result.append(dict(sample=i, before=row.get("before"), after=data))
        else:
            result.append(dict(event=i, after=data))
    count = "samples" if mode == "sim" else "events"
    return result + [dict(status="ok", engine=engine, checked=len(rows), **{count: len(rows)})]


def run(work, cmd, text, code=0, error=None):
    p = subprocess.run(cmd, cwd=work, input=text, text=True, capture_output=True, timeout=60)
    require(p.returncode == code and (error in p.stderr if error else not p.stderr),
            (cmd, p.returncode, p.stderr[:600]))
    return list(map(json.loads, p.stdout.splitlines()))


def compare(actual, expected):
    for i, (got, want) in enumerate(zip(actual, expected, strict=True), 1):
        require(got == want, (i, got, want))


def partial_writes(work, exe, body, engine):
    """Exercise uninitialized bits independently of the registered image case."""
    (work / "cold.xum").write_text(body.replace(" init IMAGE", ""))
    # Words use (value, known); zeroing a bit also makes it known.
    unknown, reset = (0, 0), (0, 8191)
    a, b, full = (0x1000, 0x1001), (0x1010, 0x1011), (0x1010, 0x1fff)
    first, second = (a, b) if "read_new" in body else (unknown, a)
    history = [
        # rst, fetch, value, marks, item after rising edge, write count
        (1, 0, 0, 0, reset, 0),
        (0, 1, 0x1234, 0x1001, first, 1),
        (0, 1, 0x0678, 0x0010, second, 2),
        (0, 0, 0, 0x0fee, second, 3),
        (0, 1, 0, 0, full, 3),
        (1, 1, 0x1fff, 0x1fff, reset, 0),
        (0, 1, 0, 0, full, 0),
    ]
    rows, want = [], []
    ports = dict.fromkeys(WIDTHS["pages"], unknown)
    for rst, fetch, value, mask, item, count in history:
        for clk in (0, 1):
            if clk:
                ports = dict(item=item, previous=reset if rst else ports["item"], writes=(count, 127))
            inputs = dict(clk=clk, rst=rst, fetch=fetch, value=value, marks=mask,
                          replace=int(mask > 0), src=2, dst=2)
            expect = {k: v if m == (1 << WIDTHS["pages"][k])-1 else None for k, (v, m) in ports.items()}
            rows.append(dict(inputs=inputs, expect=expect))
            after = {k: dict(value=v, known=m) for k, (v, m) in ports.items()}
            want.append(dict(event=len(rows), after=after))
    want.append(dict(status="ok", engine=engine, checked=len(rows), events=len(rows)))
    cmd = [exe, "cold.xum", "--engine", engine, "--events", "-", "--known-bits"]
    compare(run(work, cmd, encode(rows)), want)


def late_error(work, exe, request, mode, rows, expected):
    # Corrupt one bit of a *before* reading in implicit mode. For events flip
    # one output with the clock held low or high, well beyond the first batch.
    index = 1207
    row = rows[index - 1]
    pin = "old_a" if "old_a" in row["expect"] else "previous"
    phase = "before" if mode == "sim" else "expect"
    value = row[phase][pin]
    bad = row | {phase: row[phase] | {pin: value ^ 1}}
    (work / "late").write_text(encode(rows[:index-1] + [bad]) + "{\n")
    (work / "valid").write_text(encode(rows))
    good = request | {mode: "valid"}
    requests = [good, request | {mode: "late"}, good]
    first, failed, recovered = run(work, [exe, "--session-v1"], encode(requests), 1)
    require(first["ok"] and recovered["ok"] and not first["plan_reused"]
            and recovered["plan_reused"], "fresh plan and reused replay")
    compare(first["trace"], expected)
    compare(recovered["trace"], expected)
    compare(failed["trace"], expected[:index-1])
    diag = failed["diagnostic"]
    want = dict(index=index, kind="sample" if mode == "sim" else "event", signal=pin,
                phase="before" if mode == "sim" else "after", inputs=row["inputs"],
                actual=value, expected=value ^ 1)
    require(not failed["ok"] and diag["code"] == "E_MISMATCH" and diag["event"] == want, diag)


def engine_checks(work, exe, top, data, body, rows, mode, engine):
    path = work / (top + ".xum")
    cmd = [exe, path.name, "--" + mode, "-", "--engine", engine, "--batch-size", "239"]
    request = dict(version=1, top=path.name, engine=engine)
    if top == "meters":
        faulty = body.replace("next prior_b = count_b",
                              "next prior_b = run_b ? count_b +% delta_b : count_b")
        position, message = 8, "old_b expected=0 actual=342"
    else:
        cmd += ["--image", f"IMAGE={data}"]
        request["images"] = dict(IMAGE=str(data))
        faulty = body.replace("replace, marks)", "replace, 8191)")
        position, message = 3 if "read_new" in body else 4, "item expected=2070 actual=2748"
        if mode == "events":
            position *= 2
    label = f"sample {position} phase=after" if mode == "sim" else f"event {position}"
    text = encode(rows)
    expected = trace(rows, mode, engine)
    path.write_text(faulty)
    prefix = run(work, cmd, text, 1, f"E_MISMATCH: {label} signal={message} inputs=")
    compare(prefix, expected[:position-1])
    path.write_text(body)
    compare(run(work, cmd, text), expected)
    if mode == "events":
        compare(run(work, cmd + ["--known-bits"], text), trace(rows, mode, engine, WIDTHS[top]))
    late_error(work, exe, request, mode, rows, expected)
    print(engine, label, message, "late=1207", "restored", len(rows))


def verify(work, exe, top, variant):
    body = (HERE / (top + ".xum")).read_text()
    image = HERE / "boot.hex"
    if top == "meters":
        rows, counts = oracle.meters(variant)
        if variant:
            body = body.replace("rising(cb) reset sync high(clear_b)",
                                "falling(cb) reset sync low(clear_b)")
        checks = {"events": rows}
    else:
        rows, counts = oracle.pages(variant)
        if not variant:
            body = body.replace("read_new", "read_old")
        checks = {"sim": rows, "events": list(events(rows))}
    print(top, variant, dict(counts))
    for engine in ("interpreter", "orc"):
        for mode, sequence in checks.items():
            engine_checks(work, exe, top, image, body, sequence, mode, engine)
        if top == "pages":
            partial_writes(work, exe, body, engine)
    cmd = [exe, top + ".xum"]
    if top == "pages":
        cmd += ["--image", f"IMAGE={image}"]
    hardware(work, cmd, top, WIDTHS[top], checks["events"], counts)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    exe = parser.parse_args().compiler.resolve(strict=True)
    for top, variants in (("meters", (False, True)), ("pages", (True, False))):
        for variant in variants:
            with TemporaryDirectory() as folder:
                verify(Path(folder), exe, top, variant)


if __name__ == "__main__":
    main()
