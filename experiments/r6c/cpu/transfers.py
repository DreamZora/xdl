"""Pair each local issue with the actual Lite response, including discarded reads."""
from struct import unpack_from

from ...mcu.audit import ROM, _equal, _transactions
from .. import CMD, STATUS, control


def _done(rows, port):
    edges = [n for n, (_, _, pre) in enumerate(rows[1:], 2) for ch in ("r", "b")
             if pre[f"{port}_{ch}valid"] and pre[f"{port}_{ch}ready"]]
    return dict(zip(edges, _transactions(port, rows), strict=True))


def _control(rows, done):
    """The decoded control port is combinational, with a registered target."""
    model = control.Control()
    routed = {}
    for n, (ins, post, pre) in enumerate(rows, 1):
        label = f"sample {n} control"
        if pre is not None:
            for ch in ("ar", "aw"):
                bus, leaf = "m0_" + ch, "cfg_" + ch
                take = pre[bus+"valid"] and pre[bus+"ready"]
                forward = take and control.SRC <= pre[bus+"addr"] < control.SRC+16
                _equal(label + " " + ch, pre[leaf+"valid"] and pre[leaf+"ready"], forward)
                if forward and ch == "aw":
                    _equal(label + " write data", pre["cfg_wvalid"] and pre["cfg_wready"], 1)
                    _equal(label + " host data", pre["m0_wvalid"] and pre["m0_wready"], 1)
            if n in done and control.SRC <= done[n][1] < control.SRC+16:
                routed[n] = done[n]
        pins = dict(rst=ins["rst"])
        if pre is not None:
            pins.update({k: pre[k if k in STATUS else "cfg_"+k]
                         for k in control.INPUTS if k != "rst"})
        _, after, before = model.step(pins)
        for edge, view, expected in (("post", post, after), ("pre", pre, before)):
            if view is not None:
                for k, value in expected.items():
                    _equal(f"{label} {edge} {k}", view[k if k in CMD else "cfg_"+k], value)
    _equal("control responses", _done(rows, "cfg"), routed)
    return len(routed)


def _request(label, pre, post):
    addr = pre["local_addr"]
    write = pre["local_write_en"]
    fetch = pre["local_fetch"]
    _equal(label + " request", (pre["local_req_ready"], pre["local_size_code"],
                                pre["local_strb"], addr % 4, fetch & write), (1, 2, 15, 0, 0))
    _equal(label + " bridge launch", (post["m0_awvalid"], post["m0_wvalid"], post["m0_arvalid"]),
           (write, write, 1-write))
    return "F" if fetch else "W" if write else "R", addr, pre["local_req_data"]


def _response(label, request, pre, transfer, rom):
    op, addr, payload = request
    data = payload if op == "W" else pre["local_rsp_data"]
    _equal(label + " bridge response", transfer, (op, addr, 15 if op == "W" else 0, data, 0))
    if op == "F":
        if not ROM <= addr <= ROM + len(rom) - 4:
            raise ValueError(f"{label} fetch outside ROM")
        _equal(label + " ROM", data, unpack_from("<I", rom, addr-ROM)[0])


def decode(rows, rom):
    done = _done(rows, "m0")
    ctrl = _control(rows, done)
    useful = {}
    required, overlaps = [], []
    active = None
    killed = redirected = 0
    for n, (_, post, pre) in enumerate(rows[1:], 2):
        label = f"sample {n}"
        if (pre["retire"] and pre["insn"] & 127 in (0x37, 0x13, 0x33, 0x63, 0x6f)
                and ROM <= pre["pc"] < ROM+len(rom)-4):
            required.append(n)
        _equal(label + " bridge idle", pre["local_req_ready"], int(active is None))
        _equal(label + " response ready", pre["local_rsp_ready"], int(active is not None))
        _equal(label + " response", (pre["local_rsp_valid"], pre["local_rsp_error"]),
               (int(n in done), 0))
        if pre["local_req_valid"]:
            request = _request(label, pre, post)
            _equal(label + " trap issue", pre["trap"], 0)
            discard = False
            if pre["retire"]:
                overlaps.append(n)
                _equal(label + " prefetch", request[:2], ("F", pre["pc"]+4))
                if n == len(rows):
                    raise ValueError(f"{label} unfinished prefetch")
                interrupted = bool(rows[n][2]["interrupt"])
                redirect = request[1] != pre["next_pc"]
                killed += interrupted
                redirected += redirect and not interrupted
                discard = interrupted or redirect
            active = request, discard
        if active is not None and not pre["local_req_valid"]:
            request, discard = active
            if pre["retire"] or (pre["trap"] and not discard):
                raise ValueError(f"{label} transfer crosses boundary")
            if n in done:
                _response(label, request, pre, done[n], rom)
                if not discard:
                    useful[n] = done[n]
                active = None
    _equal("outstanding local request", active, None)
    if overlaps:
        _equal("pipeline prefetches", overlaps, required)
    return useful, dict(local=len(done), ctrl=ctrl, overlap=len(overlaps),
                        discarded=killed+redirected, killed_by_irq=killed)
