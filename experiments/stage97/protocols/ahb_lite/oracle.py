"""Preschedule the local bridge and a latest-sample sensor independently of the DUT."""

from dataclasses import dataclass
from types import SimpleNamespace

from experiments.r5 import targets
from experiments.r5.bridge import INPUTS, OUTPUTS, Request


@dataclass(frozen=True)
class Visit:
    req: Request
    hold: int = 0          # local response backpressure
    cancel: int = 0        # reset t cycles after acceptance
    offer: int = -1        # inject a fresh sample t cycles after acceptance


DATA, STATUS = 0x2000, 0x2004
READ, POLL = Request(DATA), Request(STATUS)
VISITS = (
    Visit(POLL, offer=0),
    Visit(READ, hold=3, offer=5),  # replace exactly as the old value is read
    Visit(POLL),
    Visit(READ, hold=1),
    Visit(READ),                   # empty read
    Visit(Request(DATA, 1, req_data=0xDEAD1122), hold=2, offer=2),
    Visit(Request(STATUS, fetch=1)),
    Visit(Request(DATA + 2, size_code=1, strb=12)),
    Visit(Request(STATUS + 4), hold=2),
    Visit(POLL),
    Visit(READ, cancel=3),
    Visit(POLL),
    Visit(READ, cancel=5, offer=1),  # reset even if combinational OKAY
    Visit(Request(DATA, fetch=1), cancel=6, offer=4),
    Visit(POLL, offer=2),
    Visit(READ, hold=4, cancel=7, offer=6),
    Visit(POLL),
    Visit(READ, offer=4),
    Visit(POLL),
)


def sensor_rows():
    idle = dict(req_ready=1, rsp_valid=0, rsp_error=0, rsp_data=0,
                htrans=0, hready=1, hresp=0, hrdata=0)
    pins = dict(rst=1, req_valid=0, **vars(Request(0)), rsp_ready=1, arrive=0, sample=0)
    latest = valid = consumed = 0

    def observe(bus):
        return dict(bus, latest=latest, pending=valid, consumed=consumed)

    yield pins, observe(idle), observe(idle)
    for i, visit in enumerate(VISITS, 1):
        req = visit.req
        if not req.legal():
            raise ValueError("bridge must accept every scheduled transfer")
        is_data = req.addr & ~3 == DATA
        error = req.addr not in (DATA, STATUS) or req.fetch or req.write_en or req.size_code != 2
        # t=0 local request, t=1 address, then waits and OKAY or ERROR / ERROR.
        response = 2 + (3 if is_data else 0) + int(error)
        end = response + visit.hold
        if visit.cancel > end or visit.offer > (visit.cancel or end):
            raise ValueError(visit)

        def bus(t):
            if t == 0 or t > end:
                return idle
            ready = int(t == 1 or t >= response)
            fault = int(error and t in (response - 1, response))
            data = (latest if valid else 0) if is_data else valid
            return dict(req_ready=0, htrans=2 if t == 1 else 0, hready=ready, hresp=fault,
                        hrdata=data if t == response and not error else 0,
                        rsp_valid=int(t >= response), rsp_error=int(t >= response and error),
                        rsp_data=reply if t > response else data if t == response and not error else 0)

        for t in range((visit.cancel or end) + 1):
            pins = dict(rst=int(0 < t == visit.cancel), req_valid=int(t == 0), **vars(req),
                        rsp_ready=int(t < response or t == end), arrive=int(t == visit.offer),
                        sample=0xA0050000 + i * 0x100 + t)
            before = observe(bus(t))
            if pins["rst"]:
                latest = valid = consumed = 0
            else:
                if t == response:
                    reply = before["hrdata"]
                    if is_data and not error and valid:
                        valid = 0
                        consumed += 1
                if pins["arrive"]:
                    latest, valid = pins["sample"], 1
            yield pins, observe(idle if pins["rst"] else bus(t+1)), before


SENSOR = SimpleNamespace(
    SOURCES=("capture_loop.xum",),
    INPUTS={k: v for k, v in INPUTS.items() if not k.startswith("h")} | dict(arrive=1, sample=32),
    OUTPUTS={k: v for k, v in OUTPUTS.items() if not k.startswith("h")} |
            dict(htrans=2, hready=1, hresp=1, hrdata=32, latest=32, pending=1, consumed=8),
)
DUAL = SimpleNamespace(SOURCES=("dual.xum",), INPUTS=targets.INPUTS, OUTPUTS=targets.OUTPUTS)

# 1-based first visible differences for a premature and a missed consumption.
SENSOR_FIRST = {
    "consume_wait": (7, "after", "pending", 1, 0),
    "require_local_ready": (10, "after", "consumed", 1, 0),
}
