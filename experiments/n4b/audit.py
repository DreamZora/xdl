"""Independent CPU, wire, channel, grant and terminal memory checks."""
from hashlib import sha256

from ..axi_lite import protocol
from ..mcu.uart import decode
from ..n4a import layout
from . import arbiter, control, firmware
from .firmware.audit import check
from .generate import LITE


def scan(rows, profile):
    if len(rows) != control.SIZE//4:
        raise ValueError("incomplete memory scan")
    rom, ram = firmware.image(profile), layout.expected()
    final = bytearray()
    for i, (pins, post, pre) in enumerate(rows):
        if pins != dict(rst=1, inject=int(profile.endswith("_retry")), scan=1, scan_addr=i):
            raise ValueError(f"invalid scan inputs at {i}")
        for edge, addr in ((pre, firmware.STOP if i == 0 else firmware.BASE), (post, firmware.BASE)):
            if (edge["local_req_valid"], edge["local_fetch"], edge["local_addr"],
                    edge["local_write_en"]) != (1, 1, addr, 0):
                raise ValueError(f"scan word {i}: wrong reset offer")
            for key, value in edge.items():
                if key != "local_req_valid" and value and (
                    key.endswith("valid") or key in ("wr_fire", "rd_fire", "store", "retire",
                                                     "trap", "irq", "grant", "start", "ack")):
                    raise ValueError(f"scan word {i}: active {key}")
            for key, data in (("probe_rom", rom), ("probe_ram", ram)):
                offset = 4*i % len(data)
                observed = edge[key].to_bytes(4, "little")
                if observed != data[offset:offset+4]:
                    raise ValueError(f"scan word {i}: wrong {key} at byte offset {offset:#x}")
        final.extend(post["probe_ram"].to_bytes(4, "little"))
    return bytes(final)


def _channels(rows, prefix):
    for pins, post, pre in rows:
        yield (dict(rst=pins["rst"]), {k: post[prefix+k] for k in LITE},
               {k: pre[prefix+k] for k in LITE} if pre else None)


def audit(case, *, inject_faults=False):
    profile = case.profile
    body = case.rows[:case.samples]
    final = scan(case.rows[case.samples:], profile)
    cpu = check(body, profile)
    memory = arbiter.audit(body, profile, final)
    if cpu["scratch"] != sum(memory["scratch"]):
        raise ValueError("different CPU and physical RAM work-loop counts")
    if memory["memory_sha256"] != sha256(final).hexdigest():
        raise ValueError("scan and replay digests differ")
    wire = decode(body)
    if wire != [49, 50] or wire != cpu["uart"]:
        raise ValueError(f"incorrect serial stream {wire!r}")
    lite = {}
    for prefix in ("m0_", "cfg_", "c_", "uart_"):
        bus = protocol.check(_channels(body, prefix), single=True)
        lite[prefix] = bus["handshakes"]
    if lite["uart_"]["w"] != len(wire) or lite["uart_"]["r"] != cpu["scratch"]+3:
        raise ValueError("missing UART transfer")
    collisions = [n for n, (_, _, pre) in enumerate(body[1:], 2) if pre["c_req"] and pre["d_req"]]
    if memory["collisions"] != len(collisions):
        raise ValueError("incorrect arbitration coverage")
    memory["contested"] = collisions
    return dict(samples=len(body), scan=len(case.rows)-len(body), cpu=cpu, uart=wire, lite=lite,
                memory=memory, observation_faults=arbiter.faults(body, profile, final) if inject_faults else {})
