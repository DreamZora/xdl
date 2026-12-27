"""Whole frames and explicit reservations. Do not step a DUT-like CRC or FSM."""
from dataclasses import dataclass
from zlib import crc32

INPUTS = dict(rst=1, start=1, body=8, dv=1, rx_data=8, rx_error=1)
OUTPUTS = dict(tx_ready=1, pull=1, tx_en=1, tx_data=8, push=1, received=8, rx_good=1, rx_bad=1)
HEADER = bytes.fromhex("55 55 55 55 55 55 55 d5")
A = bytes.fromhex("ffffffffffff02000000000188b5") + bytes(range(46))
B = bytes.fromhex("02000000000102000000000288b6") + bytes((173*i + 255) % 256 for i in range(46))
C = bytes.fromhex("02000000000202000000000188b5") + bytes([0, 255])*23


def packet(body):
    return HEADER + body + crc32(body).to_bytes(4, "little")


def valid(data, errors):
    return (len(data) == 72 and data[:8] == HEADER and not errors
            and crc32(data[8:-4]) == int.from_bytes(data[-4:], "little"))


def flip(raw, index):
    return raw[:index] + bytes([raw[index] ^ 1]) + raw[index+1:]


@dataclass(frozen=True)
class Plan:
    name: str
    tx: bytes
    rx: bytes
    errors: tuple = ()
    cut: int | None = None


PLANS = (
    Plan("broadcast", A, packet(A)),
    Plan("fcs_bit", B, flip(packet(A), 71)),
    Plan("recovery", C, packet(B)),
    Plan("preamble", B, flip(packet(B), 3)),
    Plan("delimiter", A, flip(packet(A), 7)),
    Plan("data_bit", B, flip(packet(C), 28)),
    Plan("short", C, packet(A)[:24]),
    # 72 + 128 valid octets, including the right FCS for the oversized body.
    Plan("wrapped_length", A, packet(B + bytes(range(128)))),
    Plan("phy_in_header", B, packet(A), (0,)),
    Plan("phy_in_body", C, packet(C), (29,)),
    Plan("phy_in_fcs", A, packet(B), (71,)),
    Plan("truncated_fcs", B, packet(B)[:-1]),
    Plan("before_reset", C, packet(C)),
    Plan("reset_body", B, packet(A), cut=35),
    Plan("after_body", A, packet(C)),
    Plan("reset_fcs", C, packet(B), cut=70),
    Plan("after_fcs", B, packet(A)),
)
FAULTS = {
    "delimiter": ("slot == 7 ? 213", "slot == 7 ? 212", (9, "after", "tx_data", "11010101", "11010100")),
    "gap": ("slot == 83", "slot == 82", (84, "after", "tx_ready", "0", "1")),
    "unchecked_fcs": (" & (inbound == RESIDUE)", "", (158, "after", "rx_good", "0", "1")),
}


def schedule():
    """Indices relative to the launch edge, starting at zero."""
    idle = dict.fromkeys(OUTPUTS, 0)
    idle["tx_ready"] = 1
    yield dict.fromkeys(INPUTS, 1), idle
    for plan in PLANS:
        wire = packet(plan.tx)
        ok = valid(plan.rx, plan.errors)
        stop = plan.cut if plan.cut else max(len(plan.rx), len(wire))+12
        for offset in range(stop):
            body = plan.tx[offset-8] if 8 <= offset < 68 else 165
            tx = offset < len(wire)
            rx = offset < len(plan.rx)
            dv = plan.rx[offset] if rx else 90
            data = rx and 8 <= offset < 68
            finish = offset == len(plan.rx)
            # Ignore requests while sending or while the last gap slot is consumed.
            pins = dict(rst=0, start=int(offset in (0, 17, 76, 83)), body=body, dv=int(rx),
                        rx_data=dv, rx_error=int(offset in plan.errors))
            outputs = dict(tx_ready=int(offset >= 83), pull=int(7 <= offset < 67),
                           tx_en=int(tx), tx_data=wire[offset] if tx else 0,
                           push=int(data), received=dv if data else 0,
                           rx_good=int(finish and ok), rx_bad=int(finish and not ok))
            yield pins, outputs
        if plan.cut:
            yield dict.fromkeys(INPUTS, 1), idle


def rows():
    before = None
    for pins, expected in schedule():
        after = {k: dict(value=expected[k], known=(1 << w)-1) for k, w in OUTPUTS.items()}
        yield dict(inputs=pins, before=before, after=after)
        before = after


def transactions(observed):
    """Check physical bytes and application commits, including canceled prefixes."""
    count = dict(sent=0, accepted=0, discarded=0, canceled=0, tx_bytes=0, tentative=0)
    stream = iter(observed)
    next(stream)  # first synchronous reset
    for p in PLANS:
        stop = p.cut if p.cut else max(len(p.rx), 72)+12
        records = [next(stream) for _ in range(stop)]
        tx = bytes(r["tx_data"] for r in records if r["tx_en"])
        rx = bytes(r["received"] for r in records if r["push"])
        decisions = [(i, r["rx_good"], r["rx_bad"]) for i, r in enumerate(records)
                     if r["rx_good"] or r["rx_bad"]]
        passed = valid(p.rx, p.errors)
        expected = [] if p.cut else [(len(p.rx), int(passed), int(not passed))]
        if tx != packet(p.tx)[:stop] or rx != p.rx[:stop][8:68] or decisions != expected:
            raise ValueError(f"{p.name}: incorrect packet or decision {decisions}")
        count["tx_bytes"] += len(tx)
        count["tentative"] += len(rx)
        if p.cut:
            reset = next(stream)
            if any(v for k, v in reset.items() if k != "tx_ready"):
                raise ValueError("stale data after reset")
            count["canceled"] += 1
        else:
            count["sent"] += 1
            count["accepted" if passed else "discarded"] += 1
    if next(stream, None) is not None:
        raise ValueError("unexpected trailing output")
    return count
