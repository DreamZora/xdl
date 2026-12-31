"""R5.2 blocking manager. Schedule each response from the input plan alone."""
from collections import Counter
from dataclasses import dataclass
from itertools import product

from ...example_history import ROOT

SOURCES = [ROOT / "examples/ahb/AhbBridge.xdl"]
GRAPH = {"AhbBridge": {}}
INPUTS = dict(rst=1, req_valid=1, fetch=1, addr=32, write_en=1, size_code=2,
              strb=4, req_data=32, rsp_ready=1, hready=1, hresp=1, hrdata=32)
OUTPUTS = dict(req_ready=1, rsp_valid=1, rsp_error=1, rsp_data=32, htrans=2, hsize=3,
               haddr=32, hwrite=1, hwdata=32, hprot=4, hburst=3, hmastlock=1)
QUIET = dict(dict.fromkeys(OUTPUTS, 0), hprot=3)
IDLE = dict(QUIET, req_ready=1)


@dataclass(frozen=True)
class Request:
    addr: int
    write_en: int = 0
    size_code: int = 2
    strb: int = 15
    req_data: int = 0
    fetch: int = 0

    def legal(self):
        size = 1 << self.size_code
        if size > 4 or self.addr % size or self.strb != ((1 << size) - 1) << (self.addr % 4):
            return False
        if self.fetch:
            return size == 4 and not self.write_en
        return bool(self.write_en or size == 4 or (self.addr & ~3) not in (0x1004, 0x1078))


@dataclass(frozen=True)
class Plan:
    req: Request
    grant: int = 0  # Additional HREADY-low cycles while issuing NONSEQ.
    wait: int = 0   # OKAY wait states before the final OKAY or two-cycle ERROR.
    error: int = 0
    hold: int = 0   # Additional cycles until the local CPU accepts its response.
    reset: int = 0  # Cancel at this offset from local acceptance, zero disables.


def plans():
    write = Request(0x80000403, 1, 0, 8, 0x44000000)
    read = Request(0x80000402, 0, 1, 12)
    rx = Request(0x1007, 0, 0, 8)
    yield Plan(write, grant=2, wait=2, hold=1)
    yield Plan(Request(0x80000004, fetch=1))
    yield Plan(read, hold=3)
    yield Plan(write, wait=1, error=1, hold=2)
    yield Plan(read, error=1)
    yield Plan(rx, hold=1)
    yield Plan(Request(0x107A, 0, 1, 12))
    yield Plan(Request(0xFFFFFFFF, 0, 0, 8), wait=17, hold=13)
    yield Plan(Request(0xFFFFFFFC, fetch=1), error=1)
    yield Plan(Request(0xFFFFFFFC, 1, req_data=0x76543210))
    yield Plan(Request(0), error=1, wait=9, hold=2)
    # Cancel an address, a data wait, either error beat, an apparent OKAY
    # completion, a buffered response and a local rejection. Reissue after reset.
    yield Plan(write, grant=3, reset=2)
    yield Plan(read, reset=1)
    yield Plan(write, wait=4, reset=4)
    yield Plan(read, error=1, reset=2)
    yield Plan(write, error=1, reset=3)
    yield Plan(write, reset=2)
    yield Plan(read, hold=2, reset=4)
    yield Plan(rx, hold=1, reset=2)
    yield Plan(read, grant=3, wait=4)
    # Three words: ordinary memory, RX, interrupt claim. Cross every lane,
    # size, mask and access type, including malformed requests from the CPU.
    for base, lane, size, mask, wr, fetch in product(
            (0x80000400, 0x1004, 0x1078), range(4), range(4), range(16), (0, 1), (0, 1)):
        data = 0xA5430000 | (lane << 12) | (size << 8) | (mask * 17)
        yield Plan(Request(base+lane, wr, size, mask, data, fetch))


def transaction(plan, following, index):
    """Cycle zero takes the request. The next offer is stable until accepted."""
    req = plan.req
    legal = req.legal()
    address = 1 + plan.grant
    response = address + plan.wait + plan.error + 1 if legal else 1
    end = response + plan.hold
    if not 0 <= plan.reset <= end or (not legal and (plan.grant or plan.wait or plan.error)):
        raise ValueError(f"invalid schedule for {plan}")

    def word(t):
        return 0xA0000000 + 256 * index + t

    def view(t, pins):
        if t == 0:
            return IDLE.copy()
        if not legal:
            return dict(QUIET, rsp_valid=1, rsp_error=1)
        if t <= address:
            return dict(QUIET, htrans=2, hsize=req.size_code, haddr=req.addr,
                        hwrite=req.write_en, hprot=2 if req.fetch else 3)
        if t <= response:
            # Immediately after accepting the address the old HRDATA can
            # appear combinationally. Only the next leading edge can transfer.
            valid = pins["hready"]
            error = valid and pins["hresp"]
            return dict(QUIET, hwdata=req.req_data if req.write_en else 0,
                        rsp_valid=valid, rsp_error=error,
                        rsp_data=pins["hrdata"] if valid and not error and not req.write_en else 0)
        return dict(QUIET, rsp_valid=1, rsp_error=plan.error,
                    rsp_data=word(response) if not req.write_en and not plan.error else 0)

    for t in range((plan.reset or end) + 1):
        active = req if t == 0 else following
        stalled = legal and (0 < t < address or address < t < response)
        pins = dict(rst=int(t != 0 and t == plan.reset), req_valid=int(active is not None),
                    **vars(active or Request(0)), rsp_ready=int(t < response or t == end),
                    hready=int(not stalled), hresp=int(plan.error and response-1 <= t <= response),
                    hrdata=word(t))
        before = view(t, pins)
        after = IDLE.copy() if t == end or pins["rst"] else view(t+1, pins)
        yield pins, after, before


def suite():
    schedule = list(plans())
    quiet = dict(dict.fromkeys(INPUTS, 0), hready=1)
    rows = [(dict(quiet, rst=1), IDLE.copy(), QUIET.copy())]
    for index, plan in enumerate(schedule):
        following = schedule[index+1].req if index+1 < len(schedule) else None
        rows.extend(transaction(plan, following, index))
    rows.append((quiet, IDLE.copy(), IDLE.copy()))
    return rows


def coverage(rows):
    """Count pre-edge transfers independently of post-edge combinational levels."""
    counts = Counter()
    pending = None
    error_started = False
    accepted = False
    for n, (pins, _, pre) in enumerate(rows, 1):
        if pins["rst"]:
            counts["cancelled"] += int(accepted)
            counts["bus_cancelled"] += int(pending is not None)
            accepted = error_started = False
            pending = None
            continue
        if pre["req_ready"] and pins["req_valid"]:
            if accepted:
                raise ValueError(f"sample {n}: multiple requests")
            accepted = True
            counts["accepted"] += 1
        if pre["htrans"]:
            if not accepted or pending is not None or pre["htrans"] != 2:
                raise ValueError(f"sample {n}: unexpected address")
            if pins["hready"]:
                pending = "write" if pre["hwrite"] else "fetch" if pre["hprot"] == 2 else "read"
                counts["address"] += 1
                counts[pending] += 1
                counts[f'size_{pre["hsize"]}'] += 1
            else:
                counts["address_wait"] += 1
        elif pending is not None:
            if error_started and not (pins["hready"] and pins["hresp"]):
                raise ValueError(f"sample {n}: missing ERROR second beat")
            if pins["hready"]:
                if not pre["rsp_valid"] or pre["rsp_error"] != int(error_started) or pins["hresp"] != int(error_started):
                    raise ValueError(f"sample {n}: bad completion or single-beat ERROR")
                counts["completed"] += 1
                counts["errors"] += int(error_started)
                pending = None
                error_started = False
            else:
                if pre["rsp_valid"]:
                    raise ValueError(f"sample {n}: premature local response")
                error_started = bool(pins["hresp"])
                counts["error_first" if error_started else "data_wait"] += 1
        if pre["rsp_valid"]:
            if not accepted:
                raise ValueError(f"sample {n}: orphan local response")
            if pins["rsp_ready"]:
                counts["delivered"] += 1
                counts["local_errors"] += pre["rsp_error"]
                accepted = False
            else:
                counts["backpressure"] += 1
    if accepted or pending is not None or counts["accepted"] != counts["delivered"] + counts["cancelled"]:
        raise ValueError("unaccounted local requests")
    if counts["address"] != counts["completed"] + counts["bus_cancelled"]:
        raise ValueError("unaccounted AHB transfers")
    return dict(counts)
