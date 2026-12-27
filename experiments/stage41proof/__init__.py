"""Exhaust one queue transition on the candidate's two direct netlists."""
from itertools import product
from pathlib import Path

from ..stage40b import require

HERE = Path(__file__).resolve().parent
FORMATS = ("rtlil", "gates")
STATE = "q0 q1 q2 q3 active queued occupied meta0 meta1 meta2 meta3".split()
CUT = "core$selected core$valid core$multiple".split()
FAULTS = {
    "prefix": ("push ? appended : remaining", "remaining"),
    "payload": ("fourth ? q3 : word", "fourth ? q1 : word"),
}


def prelude(fmt, lag):
    state = " ".join(f"Dispatch/w:{wire}" for wire in STATE)
    cut = " ".join(f"Dispatch/w:{wire}" for wire in CUT)
    return f"""read_rtlil dut.{fmt}
hierarchy -check -top Dispatch
check -assert
write_json original-{fmt}.json
select -assert-count 1 Dispatch/c:core
delete Dispatch/c:core
select -assert-count {len(STATE)} {state}
expose {state}
select -assert-count {len(CUT)} {cut}
expose -input {cut}
read_verilog step.v
chparam -set L {lag} Step
prep -top Step -flatten
check -assert
"""


def check_wiring(modules):
    require(set(modules) == {"Dispatch", "Probe$W$65"}, "unexpected modules")
    top = modules["Dispatch"]
    child = top["cells"]["core"]
    require(child["type"] == "Probe$W$65", "unexpected child")
    pins = {"clk": 1, "req": 65, "selected": 65, "valid": 1, "multiple": 1}
    require(set(child["connections"]) == set(pins), "unexpected child pins")
    exposed = []
    for name, width in pins.items():
        output = "core$"+name in CUT
        wire = "core$"+name if output else name
        bits = top["netnames"][wire]["bits"]
        require(len(bits) == width and bits == child["connections"][name] and
                child["port_directions"][name] == ("output" if output else "input"),
                f"unexpected binding for {name}")
        if output:
            exposed.extend(bits)
        else:
            require(bits == top["ports"][name]["bits"], f"unexpected input {name}")
    require(len(set(exposed)) == 67 and all(isinstance(n, int) for n in exposed), "aliased cut")


def assignments(options):
    return " ".join(f"-set-at 1 {k} {v}" for k, v in options.items())


def witness_cases():
    # Each feasible combination of current queue length and return. Exercise both
    # acceptance and backpressure. Extra in-flight entries are unrestricted in the proof.
    for queued, returned, ready in product(range(5), (0, 1), (0, 1)):
        count = queued + returned
        if count > 4:
            continue
        transfer = int(bool(count and ready))
        yield dict(legal=1, queued=queued, occupied=count, returned=returned,
                   ready_out=ready, rst=0, cancel=0, offer=1,
                   take=transfer, enter=int(count-transfer < 4))


def script(fmt, lag, fault=None):
    head = prelude(fmt, lag)
    if fault:
        require(fault in FAULTS, fault)
        prefix = fault == "prefix"
        state = dict(legal=1, rst=0, cancel=0, offer=1, queued=0 if prefix else 4,
                     returned=int(prefix), ready_out=int(not prefix))
        check = "state_ok" if prefix else "words_ok"
        return (head + f"sat -seq 2 {assignments(state)} -prove-skip 1 -prove {check} 1 "
                "-show-ports -show dut.q1 -show dut.q2 -show dut.q3 -timeout 30 -falsify\n")
    queries = [dict(legal=1), dict(rst=1, cancel=0), dict(rst=0, cancel=1), dict(rst=1, cancel=1)]
    for state in queries:
        head += f"sat -seq 2 {assignments(state)} -prove-skip 1 -prove ok 1 -timeout 30 -verify\n"
    for state in witness_cases():
        head += f"sat -seq 1 {assignments(state)} -show active -timeout 30\n"
    return head
