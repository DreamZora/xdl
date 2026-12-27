"""Associate offers, accepted requests and replies without following DUT state."""
from dataclasses import dataclass

from ...rv32.contract import BASE
from . import RX, TX

RETIRE = ("retire", "pc", "insn", "next_pc", "rd_we", "rd", "rd_data",
          "mem_addr", "rmask", "wmask", "mem_data", "fault", "csr_read", "csr_write",
          "trap", "interrupt")
REQUEST = ("req_valid", "fetch", "addr", "write_en", "size_code", "strb", "wdata")


def _check(n, signals, expected):
    for pin, want in expected.items():
        value = signals.get(pin)
        if type(value) is not int or value != want:
            raise ValueError(f"sample {n} {pin}: expected {want}, observed {value}")


@dataclass
class Offer:
    kind: str
    addr: int
    issued: int
    mask: int = 15
    payload: int = 0
    accepted: int = 0
    younger: bool = False
    cancelled: bool = False

    def fields(self):
        return dict(req_valid=1, fetch=int(self.kind == "F"), addr=self.addr,
                    write_en=int(self.kind == "W"), size_code=0 if self.mask == 8 else 2,
                    strb=self.mask, wdata=self.payload)


def _overlaps(event):
    return (event["insn"] & 127 in (0x13, 0x33, 0x17, 0x37, 0x63, 0x67, 0x6f)
            and BASE <= event["pc"] < BASE+1020)


def _next(n, event, fetched, accessed):
    if not event or event.get("interrupt"):
        raise ValueError(f"sample {n} req_valid: no instruction owns this offer")
    if not fetched:
        return Offer("F", event["pc"], n)
    if accessed or "mem_addr" not in event:
        raise ValueError(f"sample {n} req_valid: duplicate or wrong-path access")
    if "wmask" in event:
        return Offer("W", event["mem_addr"], n, event["wmask"], event["mem_data"])
    return Offer("R", event["mem_addr"], n, event["rmask"])


def inspect(rows, plan, *, overlap):
    if not rows:
        raise ValueError("empty trace")
    log = dict(requests=[], responses=[], commits=[], interrupts=[], effects=[],
               stalled=[], speculative=[], discarded=[])
    offer = None
    fetched = accessed = False
    index = 0
    # Device state changes exactly at request acceptance, before any reply.
    rx = 0x5a
    for n, (pins, after, pre) in enumerate(rows, 1):
        _check(n, pins, {"rst": int(n == 1)})
        if n == 1:
            continue
        event = plan[index] if index < len(plan) else None
        boundary = pre["retire"] or pre["trap"]
        if boundary and not event:
            raise ValueError(f"sample {n}: extra retirement or trap")
        _check(n, pre, {k: event.get(k, 0) if boundary else 0 for k in RETIRE})

        # An interrupt can kill an earlier offer even on its response edge.
        if pre["interrupt"]:
            _check(n, pins, {"meip": 1})
            _check(n, after, dict(mepc=event["pc"], mcause=0x8000000b, mtval=0, mstatus=0x1880))
            if offer:
                if not offer.younger or offer.issued != n-1:
                    raise ValueError(f"sample {n}: interrupt during a non-cancellable access")
                offer.cancelled = True
            if fetched or accessed:
                raise ValueError(f"sample {n}: interrupt after consuming an instruction")
            log["interrupts"].append([n, event["pc"]])
            index += 1
        elif pre["retire"]:
            if offer or not fetched or accessed != ("mem_addr" in event):
                raise ValueError(f"sample {n} retire: instruction or data response still missing")
            log["commits"].append([n, event["pc"], pre["rd"], pre["rd_data"]])
            index += 1
            fetched = accessed = False
            if overlap and _overlaps(event):
                seq = event["pc"] + 4
                offer = Offer("F", seq, n, younger=True, cancelled=seq != event["next_pc"])
                log["speculative"].append([n, seq])

        accepted = bool(offer and offer.accepted)
        _check(n, pre, {"rsp_ready": int(accepted)})
        if pre["req_valid"] and not offer:
            if boundary:
                raise ValueError(f"sample {n} req_valid: cannot overlap this boundary")
            offer = _next(n, event, fetched, accessed)
        if offer and not accepted:
            _check(n, pre, offer.fields())
            if not pins["req_ready"]:
                log["stalled"].append(n)
            else:
                offer.accepted = n
                log["requests"].append([n, offer.kind, offer.addr, offer.mask, offer.payload])
                if offer.kind == "R" and offer.addr == RX:
                    log["effects"].append([n, "pop", rx])
                    rx = 0
                if offer.kind == "W" and offer.addr == TX:
                    log["effects"].append([n, "send", offer.payload])
        else:
            _check(n, pre, dict.fromkeys(REQUEST, 0))

        if pins["rsp_valid"]:
            if not accepted:
                raise ValueError(f"sample {n} rsp_valid: no earlier accepted request")
            log["responses"].append([n, offer.accepted, pins["rsp_error"], pins["rdata"]])
            if offer.cancelled:
                log["discarded"].append([n, offer.addr, pins["rsp_error"]])
            else:
                _check(n, pins, {"rsp_error": 0})
                if offer.kind == "F":
                    _check(n, pins, {"rdata": event["insn"]})
                    fetched = True
                else:
                    if offer.kind == "R":
                        value = 0xe7c0ffee if offer.addr == 7 else log["effects"][-1][2]
                        _check(n, pins, {"rdata": value})
                    accessed = True
            offer = None

    if offer or fetched or accessed or index != len(plan):
        raise ValueError(f"sample {len(rows)}: incomplete request, response or commit sequence")
    expected = [("pop", 0x5a), ("send", 0x64)] if any(e.get("mem_addr") == RX for e in plan) else []
    if [(kind, data) for _, kind, data in log["effects"]] != expected:
        raise ValueError("wrong device side effects")
    return log
