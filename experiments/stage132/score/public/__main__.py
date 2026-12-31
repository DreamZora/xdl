"""Replay independent clocks against public oracles, hand-written SV and four Xumi outputs."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.stage78lang.replay import call, compare, require, word
from experiments.stage92.delay import Case, replace
from experiments.stage92.delay.__main__ import interpreted
from experiments.stage132.__main__ import coefficients
from experiments.stage132.device.oracle import reference

from ..hardware import collision, hardware

HERE = Path(__file__).resolve().parent
PUBLIC = HERE.parents[1]


def separate():
    inputs = dict(wc=1, wrst=1, we=1, d=2, mask=2, rc=1, rrst=1, re=1)
    rows = []

    def pulse(wc, rc, after, *, wrst=0, we=1, d=0, mask=3, rrst=0, re=1):
        pins = dict(wc=wc, wrst=wrst, we=we, d=d, mask=mask, rc=rc, rrst=rrst, re=re)
        rows.append((dict(pins, wc=0, rc=0), rows[-1][1] if rows else dict(q="xx")))
        rows.append((pins, dict(q=after)))

    pulse(1, 1, "00", wrst=1, rrst=1, d=3)
    pulse(0, 1, "xx")                  # Neither reset initializes RAM.
    pulse(1, 1, "00", rrst=1, d=2, mask=2)
    pulse(1, 1, "1x", wrst=1)
    pulse(1, 1, "1x", re=0, mask=1)
    pulse(1, 1, "10", mask=0)          # Event 12: a nonzero mask would collide.
    pulse(1, 0, "10", d=1, mask=1, rrst=1)
    pulse(0, 1, "11")
    pulse(1, 1, "11", we=0)
    pulse(0, 1, "00", rrst=1, re=0)
    pulse(0, 1, "11")
    return Case("separate", "separate", (HERE/"separate.xum").read_text(),
                inputs, dict(q=2), {}, rows, {})


def capture():
    events, counts = reference()
    require(counts.pop("events") == len(events), counts)
    rows = []
    for event in events:
        q = event["expect"]["q"]
        rows.append((event["inputs"], dict(q="x"*16 if q is None else word(q, 16))))
    inputs = dict(wc=1, wrst=1, we=1, wa=9, wd=8, mask=8, rc=1, rrst=1, re=1, ra=8)
    return Case("dual_capture", "dual_capture", (PUBLIC/"dual_capture.xum").read_text(),
                inputs, dict(q=16), {}, rows, counts)


def ports(work, exe, path, case):
    report = json.loads(call(work, exe, "memory", path))
    bank, = report["banks"]
    taps = case.top == "coefficients"
    read = ("clk", "Falling", "clear", False) if taps else ("rc", "Rising", "rrst", True)
    write = ("cfg_clk", "Rising", "cfg_rst", True) if taps else ("wc", "Rising", "wrst", True)
    for port, expected in (("read", read), ("write", write)):
        ctrl = bank[port]["control"]
        actual = tuple(ctrl[k] for k in ("clock", "edge", "reset", "active_high"))
        require(ctrl["reset_mode"] == "Sync" and actual == expected, (case.name, port, ctrl))
    require(bank["read"]["mode"] == "read_disjoint" and bank["read"]["latency"] == 1, bank)
    state = {k: report[k] for k in ("ram_bits", "read_register_bits", "register_bits")}
    expected = dict(separate=(2, 2, 0), dual_capture=(4096, 16, 0), coefficients=(30, 10, 1))
    require(tuple(state.values()) == expected[case.top], state)
    return state


def reject(work, cmd, case):
    # Attribute a forbidden ordinary read to the actual memory operand.
    bank, event, change, address = {
        "separate": ("data", 12, "mask", 0),
        "dual_capture": ("pairs", 1606, "mask", 17),
        "coefficients": ("taps", 12, "update", 0),
    }[case.top]
    for mode in ("read_old", "read_new"):
        source = replace(case.source, "read_disjoint", mode)
        (work/"bad.xum").write_text(source)
        msg = call(work, cmd[0], "bad.xum", "--emit", "ir", fails=True)
        line, = [n for n, s in enumerate(source.splitlines(), 1) if mode in s]
        column = source.splitlines()[line-1].index(bank) + 1
        require(f"bad.xum:{line}:{column}: E_CDC: {bank} belongs to" in msg and
                f"(end column {column+len(bank)})" in msg, msg)

    collision(work, cmd, case, bank, event, change, address)
    return dict(cdc=["read_old", "read_new"], collision_event=event, address=address)


def mutation(work, exe, case, hand):
    # Modify only the lane rule; retain the public input and expected output at every event.
    if case.top == "dual_capture":
        xumi = replace(case.source, "bit_at(wa, 0) ?", "!bit_at(wa, 0) ?")
        sv = replace(hand, "wa[0] ?", "!wa[0] ?")
        first = (1028, 0xEDB8, 0xB8ED)
    else:
        xumi = replace(case.source, "enable ? bit_at(addr, 0) : odd", "bit_at(addr, 0)")
        sv = replace(hand, "odd <= addr[0];\n        end", "odd <= addr[0];\n        end else odd <= addr[0];")
        first = (242, 3, 21)
    (work/"mutant.xum").write_text(xumi)
    cmd = [exe, "mutant.xum"]
    fault = compare(case.rows, interpreted(work, cmd, case))
    pin, = case.outputs
    require(pin in fault, (case.name, "missed mutation"))
    item = fault[pin]
    require((item["first"], int(item["expected"], 2), int(item["observed"], 2)) == first, fault)
    hardware(work, cmd, case, sv, fault)
    return fault


def exercise(exe, case):
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        path = (HERE if case.top == "separate" else PUBLIC)/f"{case.top}.xum"
        cmd = [exe, path]
        state = ports(work, exe, path, case)
        rejected = reject(work, cmd, case)
        fault = compare(case.rows, interpreted(work, cmd, case))
        require(not fault, (case.name, "interpreter", fault))
        hand = None if case.top == "separate" else (HERE/f"{case.top}.sv").read_text()
        costs = hardware(work, cmd, case, hand, {})
        result = dict(events=len(case.rows), state=state, rejected=rejected, costs=costs)
        if hand is not None:
            result.update(counts=case.counts, mutation=mutation(work, exe, case, hand))
        return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    exe = parser.parse_args().compiler.resolve(strict=True)
    print(json.dumps({job.top: exercise(exe, job) for job in (separate(), coefficients(), capture())},
                     indent=2, sort_keys=True))
