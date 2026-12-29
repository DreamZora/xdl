"""Concrete public-pin oracles. The stimulus generator never reads the DUT or its output."""

from itertools import product

from ...release_std.boundaries import handshakes
from ...stage6b.cases import CASES
from ...stage8c import Design
from ...stage8c.oracle import workload
from ...stage13 import cases as trial
from ...stage22.cases import quantize
from ...stage46a.oracle import stream
from ...stage46b import select, word_outputs
from ...stage46c import cases as control
from ...stage46d import arithmetic_case, shift_case
from ...stage46h import products
from ...stage48e import rotations, shifts, windows

EVENTS = {"XLevelSync", "XAsyncFifo", "XEventBridge", "XResetReady"}


def rows(vectors):
    for index, (pins, expected, *before) in enumerate(vectors):
        row = dict(inputs=pins, expect=expected)
        if index and before:
            row["before"], = before
        yield row


def crossing(design):
    # The 8c destination uses falling edges. Invert the input, keeping simultaneous events.
    events, _ = workload(design, quick=True)
    for levels, expected in events:
        yield dict(levels, clk_dst=1-levels["clk_dst"]), expected


def reset():
    previous = elapsed = 0
    for enabled, level in ((0, 0), (1, 0), (1, 1), (1, 1), (1, 0), (1, 1), (1, 0),
                           (1, 1), (0, 1), (1, 1), (1, 0), (1, 1), (1, 0), (1, 1),
                           (1, 0), (1, 1)):
        elapsed = elapsed + int(level and not previous) if enabled else 0
        previous = level
        yield dict(clk=level, rst_n=enabled), dict(ready=int(elapsed >= 3))


def ram(read_new):
    # Establish all words before reading. Reset must block a write but preserve the array.
    cells, held = list(range(8)), 0
    actions = [(1, 0, 0, 0, 0)] + [(0, 0, i, i, 255) for i in range(8)]
    actions += [(0, 1, i, 173*i % 256, i) for i in range(256)]
    actions += [(1, 1, 3, 0, 255)] + [(0, 1, i, 0, 0) for i in range(8)]
    for rst, re, addr, value, mask in actions:
        index = addr % 8
        old, before = cells[index], held
        if rst:
            held = 0
        else:
            cells[index] = old & ~mask | value & mask
            if re:
                held = cells[index] if read_new else old
        yield (dict(rst=rst, re=re, raddr=index, we=1, waddr=index, wdata=value, mask=mask),
               dict(q=held), dict(q=before))


def defaults():
    """Re-use independent mathematical and transaction models, projecting grouped pin names."""
    cases = [trial.masks(8), trial.extend(8, 8), trial.narrow(10, 8), trial.arbiter(8),
             trial.buffer(8, 3), control.modulo(8), control.bounded(15), control.edges(),
             control.pulse(3), control.sticky(8), shifts(8, 4), rotations(8, 4), windows(8, 1, 4)]
    for name, params in dict(XSyncFifo=dict(W=8, D=3), XSkid=dict(W=8), XFork2=dict(W=8),
                             XJoin2=dict(A=8, B=8), XDelay=dict(W=8, N=2)).items():
        cases.append(stream(name, params))
    probes = {case.name: list(rows(case.vectors)) for case in cases}
    probes["XStored"] = handshakes(1, 8)
    probes["XCutReady"] = handshakes(2, 8)
    probes["XLevelSync"] = list(rows(next(c for c in CASES if c.name == "level").events))
    probes["XEventBridge"] = list(rows(crossing(Design("EventBridge", 1, 1))))
    probes["XAsyncFifo"] = list(rows(crossing(Design("AsyncFifo", 8, 4))))
    probes["XResetReady"] = list(rows(reset()))
    probes["XMaskedReadOld"] = list(rows(ram(False)))
    probes["XMaskedReadNew"] = list(rows(ram(True)))
    probes["XBankSplit"] = list(rows(
        (dict(enable=e, addr=i), dict(lo=int(e and i < 4), hi=int(e and i >= 4),
                                     lo_row=i % 4, hi_row=i % 4))
        for e, i in product(range(2), range(8))))
    probes["XMux"] = list(rows(select(4, 8).vectors))
    probes["XOneHotDecode"] = list(rows((dict(index=i), dict(one_hot=1 << i, valid=1)) for i in range(8)))

    def add(name, pins, **outputs):
        probes.setdefault(name, []).append(dict(inputs=pins, expect=outputs))

    for x in range(256):
        y = word_outputs(8, x, 0)
        add("XFirstOne", dict(req=x), selected=x & -x, valid=int(x != 0), multiple=int(x.bit_count() > 1))
        add("XBinaryToGray", dict(binary=x), gray=y["gray"])
        add("XGrayToBinary", dict(gray=x), binary=y["binary"])
        add("XOneHotEncode", dict(one_hot=x), index=y["position"], valid=y["valid"], multiple=y["multiple"])
        add("XPopCount", dict(data_in=x), count=y["count"])
        add("XZeroCount", dict(data_in=x), leading=y["leading"], trailing=y["trailing"])
        add("XReduce", dict(data_in=x), any_set=y["any_set"], all_set=y["all_set"], parity=y["parity"])
        add("XMagnitude", dict(data_in=x), negative=int(x >= 128), magnitude=min(x, 256-x))
    for pins, y in quantize(10, 3, 7).vectors:
        add("XRoundEven", pins, rounded=y["rounded"], inexact=y["inexact"])
    for pins, y in products(8, 8).vectors:
        add("XUnsignedProduct", pins, product=y["unsigned_full"])
        add("XSignedProduct", pins, product=y["signed_full"])
    for pins, y in arithmetic_case(8).vectors:
        pair = dict(a=pins["a"], b=pins["b"])
        add("XAddCarry", dict(pair, carry_in=pins["extra"]), sum=y["sum"], carry_out=y["carry"],
            overflow=y["add_overflow"], unsigned_sat=y["sum_u"], signed_sat=y["sum_s"])
        add("XSubBorrow", dict(pair, borrow_in=pins["extra"]), difference=y["difference"],
            borrow_out=y["borrow"], overflow=y["sub_overflow"],
            unsigned_sat=y["difference_u"], signed_sat=y["difference_s"])
        add("XSignedOrder", pair, less=y["less"], minimum=y["minimum"], maximum=y["maximum"])
    for pins, y in shift_case(8, 1).vectors:
        add("XShift", pins, left=y["left"], right=y["right"])
        if not pins["amount"]:
            add("XShiftBy", dict(data_in=pins["data_in"], arithmetic=pins["arithmetic"]),
                left=y["fixed_left"], right=y["fixed_right"])
    return probes
