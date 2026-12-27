"""Reconstruct actual edge counts and endpoint effects from checked pins."""
from .. import baseline, model
from . import BASE, QUIET, suite


def inspect(rows):
    pending = held = None
    accepted, writes, dropped, overlap = [], [], [], []
    stalled = delayed = retired = 0
    scratch = 0x11C0FFEE
    for n, (pins, post, pre) in enumerate(rows, 1):
        if pins["rst"]:
            if n != 1 or post["addr"] != BASE:
                raise ValueError(f"sample {n}: unexpected reset")
            continue
        if pre["trap"] or pre["interrupt"] or pre["fault"]:
            raise ValueError(f"sample {n}: wrong-path error entered the machine")
        if pre["rsp_ready"] != int(pending is not None):
            raise ValueError(f"sample {n}: ready without an owner or missing ready")
        if bool(pre["retire"]):
            retired += 1
            if held or pending:
                raise ValueError(f"sample {n}: duplicate or premature retirement")
        if held and not pre["req_valid"]:
            raise ValueError(f"sample {n}: withdrawn request")
        if pre["req_valid"]:
            if pending:
                raise ValueError(f"sample {n}: multiple outstanding requests")
            fields = tuple(pre[k] for k in ("addr", "fetch", "write_en", "size_code", "strb", "wdata"))
            addr, code, store, size, mask, data = fields
            if held and held[0] != fields:
                raise ValueError(f"sample {n}: changed request")
            younger = bool(pre["retire"])
            if younger:
                if (not code or not BASE <= pre["pc"] < BASE+1020 or addr != pre["pc"]+4
                        or pre["insn"] & 127 not in (0x13, 0x17, 0x33, 0x37, 0x63, 0x67, 0x6F)):
                    raise ValueError(f"sample {n}: illegal overlap")
                if pins["req_ready"]:
                    overlap.append(n)
            if not held:
                held = fields, younger and pre["next_pc"] != addr
            if pins["req_ready"]:
                accepted.append((n, "F" if code else "W" if store else "R", addr, mask, data))
                if not code and (addr & ~3) == 4 and store:
                    byte_mask = sum(255 << (8*b) for b in range(4) if mask & (1 << b))
                    scratch = (scratch & ~byte_mask) | (data & byte_mask)
                    writes.append([n, scratch])
                pending, held = held, None
            else:
                stalled += 1
        if pins["rsp_valid"]:
            if not pending or not pre["rsp_ready"]:
                raise ValueError(f"sample {n}: unsolicited response")
            (addr, code, store, *_), cancelled = pending
            if cancelled:
                dropped.append([n, addr-BASE, pins["rsp_error"]])
            elif pins["rsp_error"]:
                raise ValueError(f"sample {n}: error on a useful request")
            elif not code and not store and (addr & ~3) == 4 and pins["rdata"] != scratch:
                raise ValueError(f"sample {n}: stale scratch word")
            pending = None
        elif pre["rsp_ready"]:
            delayed += 1
    if held or pending:
        raise ValueError("incomplete trace")
    return dict(samples=len(rows), accepted=len(accepted), retired=retired, overlap=overlap,
                dropped=dropped, request_stalls=stalled, response_stalls=delayed,
                data=[list(t) for t in accepted if t[1] != "F"], scratch_writes=writes)


def compare(rows):
    """Require the instruction interpreter to agree with every hand-written pin."""
    core = model.Core()
    for n, (pins, after, before) in enumerate(rows, 1):
        _, post, pre = core.step(pins)
        for phase, want, got in (("before", before, pre), ("after", after, post)):
            if n == 1 and phase == "before":
                continue
            if want.keys() != got.keys():
                raise ValueError(f"sample {n}: missing or extra model outputs")
            for key in QUIET:
                if want[key] != got[key]:
                    raise ValueError(f"sample {n} {phase} {key}: expected {want[key]}, model {got[key]}")


def prepare():
    combined, reports = [], {}
    for name, rows in suite().items():
        report = inspect(rows)
        if name in ("paired", "fast", "stalled", "error"):
            # Reuse the pre-R6b.2 observer. It checks every useful instruction,
            # the request/response associations, the pop and the one TX write.
            report["effects"] = baseline.audit(rows, overlap=True)["effects"]
        elif name in ("indirect", "indirect_error"):
            observed = [row[1:] for row in report["data"]]
            expected = [["W", 7, 8, 0xF8000000], ["R", 7, 8, 0],
                        ["W", 6, 12, 0xFFF80000], ["R", 6, 12, 0]]
            if observed != expected:
                raise ValueError(f"{name}: unexpected scratch or MMIO access")
        elif report["data"]:
            raise ValueError(f"{name}: spurious data access")
        report["first"] = len(combined)+1
        reports[name] = report
        if combined:
            # Synchronous reset: verify the previous final offer before the edge.
            rows[0] = rows[0][0], rows[0][1], combined[-1][1]
        combined.extend(rows)
    compare(combined)
    return combined, reports
