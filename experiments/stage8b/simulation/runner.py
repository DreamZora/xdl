"""Exercise the compiled program using only source, parameters and input vectors."""

from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ...stage7a.runner import invoke, success
from ..storage.__main__ import FAULTS
from ..storage.oracle import Case, cases, ram, word
from .trace import compare, implicit, project, samples, stimuli


def edit(source, old, new):
    if source.count(old) != 1:
        raise ValueError(f"missing or ambiguous edit: {old}")
    return source.replace(old, new)


def prepare(work, compiler, case, source):
    path = work / f"{case.top}.xdl"
    path.write_text(source)
    return [compiler, path.name, "-P", f"W={case.width}", "-P", f"D={case.depth}"]


def events(work, command, rows, widths, *, falling=False, detailed=True, expected=None):
    (work / "events.jsonl").write_text(stimuli(rows, falling))
    options = ["--events", "events.jsonl", "--batch-size", "31"]
    if detailed:
        options.append("--known-bits")
    out = success(invoke(work, command, *options))
    diff = compare(rows, widths, out, detailed)
    if diff != expected:
        raise ValueError(f"{command[1:]} {options}: first difference {diff!r}, expected {expected!r}")
    return out


def first_unknown(rows, widths):
    for index, row in enumerate(rows, 1):
        for phase in ("before", "after"):
            if phase == "before" and index == 1:
                continue
            if None in project(row[phase], widths).values():
                return index
    return None


def check_samples(work, command, case, rows, orc=None):
    _, widths = case.ports
    (work / "samples.jsonl").write_text(samples(rows))
    options = ["--sim", "samples.jsonl", "--batch-size", "31"]
    result = invoke(work, command, *options)
    rejected = first_unknown(rows, widths)
    if case.mode == "fifo":
        implicit(rows, widths, success(result))
    else:
        message = f"E_UNINITIALIZED: sample {rejected}: unknown bits on output q"
        if not rejected or result.returncode != 1 or message not in result.stderr:
            raise ValueError(f"{case.name}: expected {message!r}, got {result.stderr!r}")
        implicit(rows[:rejected - 1], widths, result.stdout, prefix=True)
    if orc:
        result = invoke(work, [orc, *command[1:]], *options, "--engine", "orc")
        message = "E_TARGET: LLVM ORC does not support memory cells"
        if result.returncode != 1 or result.stdout or message not in result.stderr:
            raise ValueError(f"{case.name}: expected {message!r}, got {result.stderr!r}")
    return rejected


def corpus_digest(source, params, rows):
    encoded = json.dumps([source, params, rows], sort_keys=True).encode()
    return sha256(encoded).hexdigest()


def regular(work, compiler, case, orc):
    rows = case.rows()
    _, widths = case.ports
    source = case.source()
    command = prepare(work, compiler, case, source)
    detailed = events(work, command, rows, widths)
    events(work, command, rows, widths, detailed=False)
    rejected = check_samples(work, command, case, rows, orc)
    falling = (case.width, case.depth) == (8, 3)
    if falling:
        command = prepare(work, compiler, case, edit(source, "rising(clk)", "falling(clk)"))
        events(work, command, rows, widths, falling=True)
    result = dict(samples=len(rows), before=sum(row["before"] is not None for row in rows),
                  falling=falling, sim_rejected_at=rejected,
                  corpus_sha256=corpus_digest(source, case.params, rows),
                  known_bits_sha256=sha256(detailed.encode()).hexdigest())
    if case.mode != "fifo":
        masks = [row["after"]["q"]["known"] for row in rows]
        result.update(partial=sum(0 < m < (1 << case.width) - 1 for m in masks),
                      unknown=masks.count(0))
    return result


def mutations(work, compiler):
    results = {}
    for name, (mode, depth, old, new, diff) in FAULTS.items():
        case = Case(mode, 8, depth)
        command = prepare(work, compiler, case, edit(case.source(), old, new))
        events(work, command, case.rows(), case.ports[1], expected=diff)
        results[name] = diff
    return results


def observed(q):
    """Read two individual bits, swap nibbles, and use bit 1 as the selector."""
    value, known = q["value"], q["known"]

    def swap(n):
        return ((n & 15) << 4) | (n >> 4)

    # Both branches agree except at bit 3. An unknown selector loses only that bit.
    chosen = word(15 if value & 2 else 7, 255 if known & 2 else 247)
    return dict(q=q, bit0=word(value & 1, known & 1), bit1=word((value >> 1) & 1, (known >> 1) & 1),
                swapped=word(swap(value), swap(known)), chosen=chosen)


def propagation(work, compiler):
    case = Case("read_now", 8, 3)
    widths = dict(q=8, bit0=1, bit1=1, swapped=8, chosen=8)
    source = edit(case.source(), "out q: uint[W]", """out q: uint[W], out bit0: bit, out bit1: bit,
    out swapped: uint[W], out chosen: uint[W]""")
    source = edit(source, "drive q = result", """drive q = result
        drive bit0 = bit_at(result, 0)
        drive bit1 = bit_at(result, 1)
        drive swapped = cat(slice(result, 3, 0), slice(result, 7, 4))
        drive chosen = bit_at(result, 1) ? 15 : 7""")
    rows = case.rows()
    for row in rows:
        for phase in ("before", "after"):
            row[phase] = observed(row[phase]["q"])
    command = prepare(work, compiler, case, source)
    for detailed in (True, False):
        events(work, command, rows, widths, detailed=detailed)
    return len(rows)


def partial_unknown(work, compiler):
    case = Case("read_new", 8, 3)
    pins = [row["inputs"] for row in case.rows()[:3]]
    # Omit the initial unwritten read. The first unknown is now a masked write.
    rows = list(ram(8, 3, case.mode, [pins[0], pins[2]]))
    if rows[1]["after"]["q"] != word(85, 85):
        raise ValueError("expected a partially known word at sample 2")
    command = prepare(work, compiler, case, case.source())
    events(work, command, rows, case.ports[1])
    return check_samples(work, command, case, rows)


def unknown_control(work, compiler):
    case = Case("read_now", 8, 3)
    rows = case.rows()[:3]
    command = prepare(work, compiler, case, case.source())
    prefix = events(work, command, rows, case.ports[1]).splitlines()[:5]
    # No write on reset, disabled write at event 4, active write at event 6.
    source = edit(case.source(), "we, mask)", "we & bit_at(result, 1), mask)")
    command = prepare(work, compiler, case, source)
    result = invoke(work, command, "--events", "events.jsonl", "--batch-size", "31", "--known-bits")
    message = "E_UNINITIALIZED: event 6: unknown write enable for memory cells"
    if result.returncode != 1 or result.stdout.splitlines() != prefix or message not in result.stderr:
        raise ValueError(f"expected {message!r} after five events, got {result.stderr!r}")
    return 6


def hierarchy(work, compiler):
    """Same specialization and address stream but different data and validity histories."""
    case = Case("read_new", 8, 3)
    (work / "Ram.xdl").write_text(case.source())
    (work / "Pair.xdl").write_text("""module Pair(
    in clk: clock, in rst: bit,
    in re: bit, in raddr: uint[2], in we: bit, in waddr: uint[2],
    in wdata: uint[8], in mask: uint[8], out left: uint[8], out right: uint[8]
) {
    sync rising(clk) reset high(rst) {
        inst a = Ram[W=8, D=3](clk=clk, rst=rst, re=re, raddr=raddr, we=we,
                              waddr=waddr, wdata=wdata, mask=mask)
        inst b = Ram[W=8, D=3](clk=clk, rst=rst, re=re, raddr=raddr, we=we,
                              waddr=waddr, wdata=wdata ^ 255, mask=mask ^ 85)
        drive left = a.q
        drive right = b.q
    }
}
""")
    rows = case.rows()
    alt = (dict(p, wdata=p["wdata"] ^ 255, mask=p["mask"] ^ 85)
           for p in (row["inputs"] for row in rows))
    for row, other in zip(rows, ram(8, 3, case.mode, alt), strict=True):
        for phase in ("before", "after"):
            if row[phase]:
                row[phase] = dict(left=row[phase]["q"], right=other[phase]["q"])
    command = [compiler, "Pair.xdl", "--lib", "Ram.xdl"]
    events(work, command, rows, dict(left=8, right=8))
    return len(rows)


def run(compiler, orc, quick):
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        configs = {}
        for case in cases():
            if quick and (case.width, case.depth) != (8, 3):
                continue
            configs[case.name] = regular(work, compiler, case, orc)
        wide = [Case("read_new", width, 3) for width in (64, 65, 128, 129)]
        return dict(configs=configs, faults=mutations(work, compiler),
                    wide={case.name: regular(work, compiler, case, None) for case in wide},
                    partial_rejected_at=partial_unknown(work, compiler),
                    propagation_samples=propagation(work, compiler),
                    unknown_control_event=unknown_control(work, compiler),
                    hierarchy_samples=hierarchy(work, compiler))
