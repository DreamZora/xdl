"""Check both clocks against accepted orders, remaining doses and an ordered receipt log."""
from collections import Counter, deque
import json
from pathlib import Path
from random import Random
import subprocess

from experiments.stage137cdchold.oracle import Route
from experiments.stage143memory.hardware import hardware as replay_hardware
from experiments.stage78lang import word
from experiments.stage92.delay import Case

HERE = Path(__file__).resolve().parent
# Number of zones, duration width, request and receipt depth.
CONFIGS = ((8, 5, 2), (3, 2, 4), (35, 7, 8))
FILES = ("station.xum", "zone_row.xum", "lane.xum", "countdown.xum", "indicator.xum")


def pins(n, w):
    inputs = dict(host_clk=1, zone_clk=1, rst_n=1, offer=1, slot=(n-1).bit_length(),
                  span=w, tag_in=6, pop=1, tick=1, pause=1, trip=1, permit=n)
    outputs = dict(ready=1, valid=1, tag_out=6, prior=w, issued=1, valves=n, warning=n, done=n)
    return inputs, outputs


def vectors(n, w, d, *, gated=False, broken=False, public=False):
    """Observe just before and after selected edges. Consume a permit per unit of water."""
    stats = Counter()
    visits = set()
    rows = []
    mask = (1 << n) - 1
    rng = Random(16500+n)
    serial = 0
    for cycle in range(24 if public else 1280):
        drain = cycle >= 1120
        reset = cycle in (0, 117, 353, 821)
        host = public or drain or (cycle % 5 and not 326 <= cycle < 373)
        field = public or drain or (cycle % 7 and not 102 <= cycle < 136)
        if reset:
            if cycle:
                stats["cancelled_commands"] += len(orders.rows)
                stats["cancelled_receipts"] += len(receipts.rows)
                stats["busy_reset"] += bool(outstanding)
            orders = Route(d)
            receipts = Route(d)
            outstanding = deque()
            ages = [0, 0]
            remaining = [0] * n
            completion = 0
            offer = None
        if not drain and not reset and offer is None and (public or rng.randrange(5)):
            tag = serial % 64
            if public:
                zone = serial % 2
                amount = 2 + serial % 3
            else:
                zone = serial % n if serial % 13 else (1 << (n-1).bit_length()) - 1
                amount = rng.choice([0, 1, 2, (1 << w)-1, rng.randrange(1 << w)])
            serial += 1
            offer = (zone, amount, tag)

        if public:
            tick, pause, trip = 1, 0, 0
            permit = mask ^ int(9 <= cycle <= 13)
            pop = int(cycle >= 17)
        else:
            tick = int(drain or rng.randrange(3) != 0)
            pause = int(not drain and cycle % 19 in (6, 7, 8))
            trip = int(not drain and cycle % 107 == 25)
            permit = mask if drain else rng.getrandbits(n)
            pop = int(drain or (cycle % 16 < 8 and not 280 <= cycle < 343))
        slot, span, tag = offer or (0, 0, 0)
        signals = dict(host_clk=0, zone_clk=1, rst_n=int(not reset), offer=int(offer is not None),
                       slot=slot, span=span, tag_in=tag, pop=pop, tick=tick,
                       pause=pause, trip=trip, permit=permit)

        def observe():
            ack = receipts.rows[0] if receipts.visible() else (0, 0)
            issued = orders.visible() and receipts.ready() and not (pause or trip)
            active = sum(1 << i for i, r in enumerate(remaining) if r)
            warning = sum(1 << i for i, r in enumerate(remaining) if r == 1)
            return dict(ready=int(orders.ready()), valid=int(receipts.visible()), tag_out=ack[0],
                        prior=ack[1], issued=int(issued), valves=active & permit,
                        warning=warning, done=completion)

        pre = observe()
        rows.append((signals, pre))
        if not reset:
            stats["simultaneous"] += host and field
            stats["host_stopped"] += not host
            stats["field_stopped"] += not field
            stats["blocked"] += field and orders.visible() and not receipts.ready()
            accepted = host and pre["ready"] and offer is not None
            if host and pop and pre["valid"]:
                assert outstanding.popleft() == pre["tag_out"], ("order", cycle)
                stats["delivered"] += 1
            reply = None
            loaded = None
            if field and pre["issued"]:
                selected, duration, ticket = orders.rows[0]
                if selected < n:
                    loaded = selected
                    visits.add(selected)
                else:
                    stats["invalid_slot"] += 1
                previous = remaining[selected] if loaded is not None else 0
                reply = (ticket, previous)
                stats["replaced"] += bool(previous)
                stats["executed"] += 1
            if field:
                completion = 0
                for i, r in enumerate(remaining):
                    if trip:
                        remaining[i] = 0
                    elif loaded == i:
                        remaining[i] = duration
                        stats["inhibited_load"] += not (permit >> i & 1)
                    elif tick and r:
                        if gated and not (permit >> i & 1):
                            stats["inhibited_tick"] += 1
                        else:
                            remaining[i] -= 1
                            if remaining[i] == 0:
                                completion |= 1 << i
                                stats["expired"] += 1
            up = [x >= 2 for x in ages]
            # Only the deliberately broken baseline consumes a blocked request.
            consume = pre["issued"]
            if broken and field and orders.visible() and not (pause or trip or receipts.ready()):
                consume = True
                index = len(receipts.rows) - int(host and pop and pre["valid"])
                assert outstanding[index] == orders.rows[0][2]
                del outstanding[index]
                stats["lost"] += 1
            receipts.advance(field, host, up[::-1], reply, pop)
            orders.advance(host, field, up, offer, consume)
            if accepted:
                outstanding.append(offer[2])
                stats["accepted"] += 1
                offer = None
            ages[0] += host
            ages[1] += field
        rows.append((dict(signals, host_clk=int(host), zone_clk=int(not field)), observe()))
    if not public:
        assert not outstanding and not offer and not orders.rows and not receipts.rows
        assert stats["accepted"] == stats["cancelled_commands"] + stats["lost"] + stats["executed"]
        assert stats["executed"] == stats["delivered"] + stats["cancelled_receipts"]
        assert all(stats[k] for k in ("simultaneous", "host_stopped", "field_stopped", "blocked",
                                     "replaced", "inhibited_load", "expired", "busy_reset"))
        assert not gated or stats["inhibited_tick"]
        assert not broken or stats["lost"]
        assert visits == set(range(n)), (visits, stats)
    return rows, dict(stats)


def encode(rows):
    return "".join(json.dumps(dict(inputs=p, expect=q), separators=(",", ":")) + "\n" for p, q in rows)


def invoke(work, args, *, data=None):
    p = subprocess.run(args, input=data, cwd=work, timeout=90, capture_output=True, text=True)
    if p.returncode:
        raise AssertionError((args[1:], p.stderr[:700], p.stdout[-200:]))
    return p.stdout


def design():
    return [FILES[0], *(t for f in FILES[1:] for t in ("--lib", f))]


def command(exe, n, w, d):
    return [exe, *design(), "-P", f"N={n}", "-P", f"W={w}", "-P", f"D={d}"]


def run_events(work, cmd, rows, engine):
    out = invoke(work, [*cmd, "--events", "-", "--engine", engine], data=encode(rows))
    trace = [json.loads(line) for line in out.splitlines()]
    assert trace.pop() == dict(engine=engine, status="ok", events=len(rows), checked=len(rows))
    for i, ((_, want), step) in enumerate(zip(rows, trace, strict=True), 1):
        assert step == dict(event=i, after=want), (engine, i, want, step)


def check_state(work, cmd, cfg, shared):
    n, w, d = cfg
    defs = json.loads(invoke(work, [*cmd, "--emit", "ir"]))["definitions"]
    modules = {v["module"]: v for v in defs.values()}
    assert len(defs) == len(modules) == 5, ("definitions", list(defs))
    assert set(modules) == {Path(name).stem for name in FILES}, list(modules)
    station = modules["station"]
    assert station["parameters"] == dict(N=n, W=w, D=d), station["parameters"]
    for kind, expected in zip(("inputs", "outputs"), pins(n, w)):
        actual = {k: p["width"] for k, p in station["signature"][kind].items()}
        assert actual == expected, (kind, actual, expected)
    for name, clock, edge in (("host", "host_clk", "rising"), ("field", "zone_clk", "falling")):
        domain = station["domains"][name]
        assert (domain["clock"], domain["edge"]) == (clock, edge), domain
        assert domain["reset"] == dict(mode="async_sync", active_high=False, release_stages=2,
                                       signal="rst_n", priority="before_update"), domain
    expected_children = {
        "station": {"row": "zone_row"},
        "zone_row": {f"zone$gen${i}": "lane" for i in range(n)},
        "lane": {"panel": "indicator", "timer": "countdown"},
        "indicator": {}, "countdown": {},
    }
    for name, targets in expected_children.items():
        children = modules[name].get("instances", {})
        actual = {k: defs[v["definition"]]["module"] for k, v in children.items()}
        assert actual == targets, (name, "instances", actual, targets)
        for inst in children.values():
            clock = "zone_clk" if name == "station" else "clk"
            assert inst["controls"] == {"clk": clock, "rst_n": "rst_n"}, (name, inst)
    width = (n-1).bit_length()
    expected_ram = {"requests$slots": (width + w + 6, d), "replies$slots": (w + 6, d)}
    memory = {k: (v["width"], v["depth"]) for k, v in station["memories"].items()}
    assert memory == expected_ram, ("queue layout", memory)
    assert not any(v.get("memories") for k, v in modules.items() if k != "station"), "local memory"
    states = {module: {k: v["width"] for k, v in item["signals"].items() if v["role"] == "register"}
              for module, item in modules.items()}
    field = {"indicator": {"finished": 1}, "countdown": {"left": w}, "zone_row": {}, "lane": {}}
    if not shared:
        field["indicator"]["mirror"] = w
    else:
        panel = modules["lane"]["instances"]["panel"]["inputs"]
        assert "remaining" in panel and "span" not in panel, ("new panel input", panel)
        driver = modules["lane"]["nodes"][panel["remaining"]]
        assert driver.get("signal") == "timer.q", ("expected timer.q", driver)
    for module, registers in field.items():
        assert states[module] == registers, ("state", module, states[module], registers)
    # Two queues with two pointers each; source, Gray, and synchronizer bits are distinct.
    p = d.bit_length()
    sync_bits = 8*p + 8
    assert sum(states["station"].values()) == 8*p + sync_bits, ("queue state", states["station"])
    return dict(instances=1 + 3*n, register_bits=8*p + n * (1 + w * (1 if shared else 2)),
                ram_bits=sum(b*d for b, d in memory.values()), synchronizer_bits=sync_bits)


def check(exe, task, work, *, orc, hardware, baseline):
    signature = json.loads(invoke(work, [exe, *design(), "--emit", "signature"]))
    assert signature["parameters"] == dict(N=8, W=5, D=2), signature["parameters"]
    result = {}
    for cfg in CONFIGS:
        n, w, d = cfg
        cmd = command(exe, n, w, d)
        rows, stats = vectors(n, w, d, gated=not baseline and task == "feature",
                              broken=baseline and task == "fix")
        run_events(work, cmd, rows, "interpreter")
        if orc:
            run_events(work, cmd, rows, "orc")
        info = check_state(work, cmd, cfg, shared=not baseline and task == "refactor")
        item = dict(events=len(rows), **info, **stats)
        if hardware:
            inputs, outputs = pins(n, w)
            levels = [(p, {k: word(q[k], bits) for k, bits in outputs.items()}) for p, q in rows]
            case = Case(task, "station", (work / FILES[0]).read_text(), inputs, outputs,
                        dict(N=n, W=w, D=d), levels, stats)
            item["hardware"] = replay_hardware(work, cmd, case)
        result[f"N{n}_W{w}_D{d}"] = item
    return result


def score(exe, task, work, *, orc=False, hardware=False):
    """Score a complete candidate. Hardware and optional engine checks use the same events."""
    assert task in ("feature", "fix", "refactor"), task
    return check(exe, task, work, orc=orc, hardware=hardware, baseline=False)
