"""Unaligned end bytes, reloading in reverse address order and interrupted runs."""
from ...conv.reference import fixtures
from . import INPUTS
from .model import Engine, FINISH

IDLE = dict.fromkeys(INPUTS, 0)


def loads(case):
    for base, values in ((0x100, case.pixels), (0x200, case.weights)):
        raw = bytes(v & 255 for v in values)
        for offset in range(0, len(raw), 4):
            word = int.from_bytes(raw[offset:offset+4].ljust(4, b"\xa5"), "little")
            yield dict(load=1, offset=base+offset, data_in=word)


def suite():
    engine, rows, groups = Engine(), [], {}

    def step(**pins):
        rows.append(engine.step(IDLE | pins))

    def start(name):
        groups[name] = len(rows) + 1
        step(clear=1)

    def complete(name, case):
        start(name)
        # Deliberately attempt to replace both input memories while running.
        for edge in range(1, FINISH+1):
            step(index=174, load=int(edge in (1, 2, 3)), offset=0x200 if edge == 2 else 0x100)
        if (case.sums, case.quantized) != (engine.case.sums, engine.case.quantized):
            raise ValueError(f"{name}: raw memory inputs differ from fixture")
        for i in range(256):
            step(index=(i*73) % 256)

    mixed, probe, limits = fixtures()
    step(rst=1, clear=1)
    for command in loads(mixed):
        step(**command)
    for addr in (0, 0x101, 0x1c0, 0x287, 0x300, 0xffc):
        step(load=1, offset=addr, data_in=0xdeadbeef)
    complete("mixed", mixed)
    complete("no_reload", mixed)
    for cmd in reversed(list(loads(probe))):
        step(**cmd)
    start("during_pack")
    step()
    step()
    start("during_output")
    for _ in range(135):
        step()
    complete("probe", probe)  # Clear when the first result would have been saved.
    for cmd in loads(limits):
        step(**cmd)
    start("last_write")
    for _ in range(FINISH-1):
        step()
    step(rst=1, load=1, offset=0x100)  # coincident with the former last write
    for _ in range(6):
        step()
    complete("limits", limits)  # RAM survives, old status and partial results do not
    return rows, groups


def audit(rows, groups):
    """Check transfer order and the complete memory readback against N3."""
    mixed, probe, limits = fixtures()
    result = {}
    for name, case in (("mixed", mixed), ("no_reload", mixed), ("probe", probe), ("limits", limits)):
        start = groups[name]
        job = rows[start:start+FINISH]
        taken = [i for i, (_, _, p) in enumerate(job, 1) if p["beat_valid"] and p["beat_ready"]]
        stalls = sum(p["beat_valid"] and not p["beat_ready"] for _, _, p in job)
        stores = [(i, pre) for i, (_, _, pre) in enumerate(job, 1) if pre["store"]]
        done = [i for i, (_, post, _) in enumerate(job, 1) if post["finished"]]
        if (len(taken), taken[0], stalls, len(stores), stores[0][0], stores[-1][0], done) != (
                486, 4, 172, 175, 136, FINISH, [FINISH]):
            raise ValueError(f"{name}: wrong handoff or completion")
        if sorted(pre["store_index"] for _, pre in stores) != list(range(175)):
            raise ValueError(f"{name}: duplicated or missing result address")
        for cycle, pre in stores:
            i = pre["store_index"]
            if (pre["store_sum"], pre["store_value"]) != (case.sums[i] & 0xffffffff,
                                                          case.quantized[i] & 255):
                raise ValueError(f"{name}: write at {cycle} differs for index {i}")
        scan = rows[start+FINISH:start+FINISH+256]
        if sorted(inp["index"] for inp, _, _ in scan) != list(range(256)):
            raise ValueError(f"{name}: missing index")
        for inp, post, pre in scan:
            i = inp["index"]
            expected = (case.sums[i] & 0xffffffff, case.quantized[i] & 255) if i < 175 else (0, 0)
            for out in (pre, post):
                if not out["finished"] or (out["sum"], out["value"]) != expected:
                    raise ValueError(f"{name}: wrong readback at index {i}")
        result[name] = dict(first_beat=taken[0], last_beat=taken[-1], transfers=len(taken), stalls=stalls,
                            first_write=stores[0][0], last_write=stores[-1][0], writes=len(stores),
                            reads=len(scan), finished=done[0])
    return result
