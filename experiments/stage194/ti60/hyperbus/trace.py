"""Digital pin observations; evaluate the complete controller without inspecting its registers."""
import json

from experiments.stage194.targets.common import check


def inputs(**edits):
    return dict(rst=0, valid=0, wr=0, addr=0, wdata=0, enable=0, dq_i=0, rwds_i=0) | edits


def idle(reset):
    return dict(ready=1-reset, done=0, error=0, rdata=0, ck=0, ck_n=1, cs_n=1, reset_n=1-reset,
                dq_oe=0, dq_o=0, rwds_oe=0, rwds_o=0)


def transaction(address, writing, payload, lanes, *, fault=None):
    # Derive byte fields from the word address, independently of the source slices.
    line, column = divmod(address, 8)
    code = ((0x20 if writing else 0xa0) << 40) | (line << 16) | column
    ca = code.to_bytes(6, "big")
    for n in range(1, 75):
        # Offer a different transaction at busy and recovery edges.
        given = inputs(valid=int(n in (1, 9, 40, 68, 71, 74)), addr=address if n == 1 else address ^ 1,
                       wr=int(writing if n == 1 else not writing), enable=lanes if n == 1 else lanes ^ 15,
                       wdata=payload if n == 1 else 0)
        if n <= 12:
            given["rwds_i"] = 1 if fault == "latency" else 3
        if not writing and 67 <= n <= 69:
            given["dq_i"] = payload >> 16 if n <= 68 else payload & 0xffff
            if n <= 68:
                given["rwds_i"] = 2 if fault == "first" else 3
            elif fault == "second":
                given["rwds_i"] = 2

        response = idle(0)
        selected = n <= (13 if fault == "latency" else 69)
        clock = int(selected and n % 4 in (2, 3))
        response.update(ready=int(n == 74), ck=clock, ck_n=1-clock, cs_n=int(not selected))
        if n <= 12:
            response.update(dq_oe=1, dq_o=ca[(n-1)//2])
        if writing and not fault and 61 <= n <= 68:
            response["rwds_oe"] = 1
            if n >= 65:
                pair = 2 if n <= 66 else 0
                masked = sum((1-((lanes >> (pair+i)) & 1)) << i for i in (0, 1))
                response.update(dq_oe=1, dq_o=(payload >> (pair*8)) & 0xffff, rwds_o=masked)
        if n == 70:
            response.update(done=1, error=int(fault is not None),
                            rdata=payload if not writing and not fault else 0)
        yield dict(inputs=given, expect=response)


def boot(indication):
    for _ in range(21):
        yield dict(inputs=inputs(rst=1, valid=1), expect=idle(1))
    for _ in range(15_000):
        yield dict(inputs=inputs(valid=1), expect=idle(0) | {"ready": 0})
    register = bytes.fromhex("600001000001ff81")
    for n in range(1, 23):
        response = idle(0)
        clock = int(n <= 16 and n % 4 in (2, 3))
        response.update(ready=int(n == 22), ck=clock, ck_n=1-clock, cs_n=int(n >= 18))
        if n <= 16:
            response.update(dq_oe=1, dq_o=register[(n-1)//2])
        given = inputs(valid=1, wr=1, rwds_i=indication if n <= 12 else 0)
        yield dict(inputs=given, expect=response)


def vectors():
    yield from boot(3)
    # Reset when both DQ and RWDS were actively driven. Never count this as a write.
    for index, row in enumerate(transaction(0x71ad35, True, 0x19374acd, 15), 1):
        yield row
        if index == 65:
            break
    yield from boot(0)
    for lanes in range(16):
        address = (0x400000 if lanes & 8 else 0) | (lanes & 7)
        data = 0x815ad327 ^ (lanes * 0x01010101)
        yield from transaction(address, True, data, lanes)
        yield from transaction(address, False, data ^ 0xffffffff, 0)
    for fault in ("latency", "first", "second"):
        yield from transaction(0x7fffff, fault == "latency", 0x892154e3, 15, fault=fault)
    yield from transaction(0x71ad35, False, 0xa17f9052, 0)


def cases():
    rows = list(vectors())
    check("samples", len(rows), 2*(21+15_022)+65+36*74)
    check("completions", sum(row["expect"]["done"] for row in rows), 36)
    check("errors", sum(row["expect"]["error"] for row in rows), 3)
    return len(rows), "".join(json.dumps(row, separators=(",", ":"))+"\n" for row in rows)
