"""Independent Ticket fields and enable/hold histories for the paired change."""

from experiments.holdout import submitted
from dataclasses import replace as changed
from difflib import SequenceMatcher
import json
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory

from experiments.stage78lang.replay import call, compare, require, word
from experiments.stage91.widths.cost import run_xumi
from experiments.stage92.delay import Case, replace
from experiments.stage92.delay.__main__ import hardware, interpreted
from experiments.stage108hold.device import mapped


HERE = Path(__file__).resolve().parent
START = (HERE/"edit/tickets.xum").read_text()
SHAPES = ((1, 1), (6, 5), (13, 8))


def vectors(w, d):
    rng = Random(13277 + w*d)
    full = (1 << w) - 1
    # rst, issue, idx, (valid, line, amount), header, lanes, fetch, hold, addr
    yield 1, 1, 0, (1, 2, 0), 1, full, 1, 0, 0
    for i in range(d):
        yield 0, 1, i, (1, i % 4, (5 + 11*i) & full), 1, full, 0, 0, 0
    yield 0, 1, 0, (0, 3, 0), 0, 1, 1, 0, 0
    yield 0, 1, 0, (1, 2, full), 1, 0, 1, 1, 0
    yield 0, 0, 0, (1, 0, full), 1, 0, 1, 0, 0
    for i in range(192):
        idx = rng.randrange(d)
        packet = (rng.getrandbits(1), rng.getrandbits(2), rng.getrandbits(w))
        yield (int(i in (43, 144)), rng.getrandbits(1), idx, packet, rng.getrandbits(1),
               rng.choice((0, full, rng.getrandbits(w))), rng.getrandbits(1), rng.getrandbits(1),
               rng.choice((idx, rng.randrange(d))))
    yield 1, 1, 0, (1, 0, full), 1, full, 1, 0, 0
    for i in range(d):
        yield 0, 0, 0, (0, 0, 0), 0, 0, 1, 0, i


def case(text, w, d):
    def pack(ticket):
        valid, line, amount = ticket
        return ((4 * valid + line) << w) | amount

    table = [None] * d
    output = dict(answer="x" * (w+3))
    rows = []
    reads = stalls = same = header_only = 0
    for rst, issue, idx, packet, header, lanes, fetch, hold, addr in vectors(w, d):
        pins = dict(clk=0, rst=rst, issue=issue, idx=idx, packet=pack(packet), header=header,
                    lanes=lanes, fetch=fetch, hold=hold, addr=addr)
        rows.append((pins, output))
        if rst:
            output = dict(answer="0" * (w+3))
        else:
            if issue:
                if table[idx] is None:
                    require(header and lanes == 2**w-1, "incomplete initialization")
                previous = table[idx] or (0, 0, 0)
                high = packet[:2] if header else previous[:2]
                amount = (previous[2] & ~lanes) | (packet[2] & lanes)
                table[idx] = (*high, amount)
                header_only += header and not lanes
            stalls += fetch and hold
            if fetch and not hold:
                reads += 1
                same += issue and addr == idx and bool(header or lanes)
                output = dict(answer=word(pack(table[addr]), w+3))
        rows.append((dict(pins, clk=1), output))
    a = max(1, (d-1).bit_length())
    widths = dict(clk=1, rst=1, issue=1, idx=a, packet=w+3, header=1, lanes=w, fetch=1, hold=1, addr=a)
    return Case(f"tickets-{w}-{d}", "tickets", text, widths, dict(answer=w+3), dict(W=w, D=d),
                rows, dict(cycles=len(rows)//2, reads=reads, holds=stalls, same=same, header_only=header_only))


def run(compiler, text, w, d, arm):
    job = case(text, w, d)
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work/"tickets.xum").write_text(text)
        cmd = [compiler, "tickets.xum", "-P", f"W={w}", "-P", f"D={d}"]
        actual = interpreted(work, cmd, job)
        diff = compare(job.rows, actual)
        if arm == "original":
            require(diff, "original did not fail")
            after = compare(job.rows[1:], actual[1:])
            for mismatch in after.values():
                mismatch["first"] += 1
            return dict(cold=diff, after_reset=after)
        require(not diff, (job.name, diff))
        ir = json.loads(run_xumi(work, *cmd, "--emit", "ir", notice=False))
        ram, = ir["memories"].values()
        require((ram["width"], ram["depth"]) == (w+3, d) and ram["read"]["mode"] == "read_new"
                and not any(sig["role"] == "register" for sig in ir["signals"].values()), ram)
        item = ir["signals"][ram["read"]["result"]]
        layout = ir["signals"]["answer"]["layout"]
        require(layout["name"] == "Ticket" and item.get("layout") == (layout if arm == "typed" else None),
                (job.name, item))
        for fmt, lang in (("sv", "-g2012"), ("v", "-g2005")):
            (work/f"dut.{fmt}").write_text(call(work, *cmd, "--emit", fmt))
            call(work, "iverilog", lang, "-tnull", "-s", job.top, f"dut.{fmt}")
        result = dict(params=job.params, counts=job.counts, generic=hardware(work, cmd, job))
        if (w, d) == SHAPES[1]:
            rows = [(job.rows[0][0], dict(answer="0" * (w+3))), *job.rows[1:]]
            result["hx8k"] = mapped(work, changed(job, rows=rows))
        return result


def score(compiler, arm):
    text = (submitted(HERE / "answers")/arm/"tickets.xum").read_text()
    require(START.split("        ram slots")[0] in text and text.count("module ") == 1, arm)
    require(("pack(packet)" in text) == (arm == "packed"), arm)
    edits = SequenceMatcher(None, START.splitlines(), text.splitlines()).get_opcodes()
    added = sum(b-a for kind, _, _, a, b in edits if kind != "equal")
    removed = sum(b-a for kind, a, b, _, _ in edits if kind != "equal")
    results = [run(compiler, text, w, d, arm) for w, d in SHAPES]
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        other = replace(text, "in packet: Ticket", "in packet: Unrelated")
        source = replace(other, "    sync", "    struct Unrelated { valid: bit, line: uint[2], amount: uint[W] }\n    sync")
        (work/"tickets.xum").write_text(source)
        check = call(work, compiler, "tickets.xum", "--emit", "ir", fails=arm == "typed")
        if arm == "typed":
            require("E_TYPE" in check, check)
        else:
            check = "accepted"
    return dict(added=added, removed=removed, shapes=results, wrong_type=check)
