"""Prepare the independent project, perform real edits and account for each accepted parcel."""
from collections import deque
from contextlib import contextmanager
import json
from shutil import copyfile, copytree
import subprocess

from experiments.stage78lang import require
from experiments.stage92.mask.clients import edit
from experiments.stage92.mask.replay import FORMATS
from experiments.stage133bind.sandbox import isolate
from experiments.stage141events.__main__ import expected
from .oracle import CASES, HERE, encoded, suite

ROOT = HERE.parents[1]
SANDBOX = "/work/experiments/stage183"
LIBS = ["dispatch.xum", "weigh.xum", "hand/conveyor.xum", "receiver/peak_port.xum",
        "receiver/peak_fold.xum", "audit.xum"]
ROOTS = ["../../stdlib", "../stage179/lib"]
IMPORTS = [arg for root in ROOTS for arg in ("--library-root", root)]
CHAIN = ["wiring", "check", "chain.json", "hand/conveyor.xum", *IMPORTS]


def prepare(compiler, folder):
    case = folder / "experiments/stage183"
    for name in ("sorter.xum", *LIBS, "original/weigh.xum", "periods.xumt", "ownership.json",
                 "chain.json", "xumi.toml", "feedback.toml", "feedback.xumb", "net.jsonl", "gross.jsonl"):
        dest = case / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        copyfile(HERE / name, dest)
    copytree(ROOT / "stdlib/std", folder / "stdlib/std")
    copytree(ROOT / "experiments/stage179/lib", folder / "experiments/stage179/lib")
    cmd = isolate(compiler, folder)
    cmd[cmd.index("--chdir") + 1] = SANDBOX
    cmd.extend(["--proc", "/proc", "/xumi"])
    return case, cmd


def design(config, *, dispatch=False):
    top, libs = ("dispatch.xum", LIBS[1:3]) if dispatch else ("sorter.xum", LIBS)
    args = [top, *(arg for lib in libs for arg in ("--lib", lib)), *IMPORTS]
    if not dispatch:
        args.extend(["--timing", "periods.xumt"])
    if config == "net":
        args.extend(["-P", "NET=true"])
    return args


def request(config, engine):
    return dict(version=1, top="sorter.xum", libs=LIBS, library_roots=ROOTS,
                timing=["periods.xumt"], events=config+".jsonl", engine=engine,
                params={"NET": True} if config == "net" else {})


def invoke(cmd, *args, code=0, data="", error=None):
    result = subprocess.run([*cmd, *args], input=data, capture_output=True, text=True, timeout=100)
    require(result.returncode == code and
            (error in result.stderr if error else not result.stderr),
            (args, result.returncode, code, error, result.stderr[:900], result.stdout[:480]))
    return result.stdout


def session(cmd, jobs, *, code=0):
    text = invoke(cmd, "--session-v1", data=encoded(jobs), code=code)
    replies = list(map(json.loads, text.splitlines()))
    require(len(replies) == len(jobs), (len(jobs), len(replies)))
    return replies


def json_result(cmd, *args, **options):
    return json.loads(invoke(cmd, *args, **options))


@contextmanager
def replace(path, new):
    previous = path.read_text()
    require(previous != new, ("ineffective edit", path))
    path.write_text(new)
    try:
        yield
    finally:
        path.write_text(previous)


def crossed(text):
    wrong = edit(text, "mass = mass_a, tare = tare_a", "mass = mass_a, tare = tare_b")
    return edit(wrong, "mass = mass_b, tare = tare_b", "mass = mass_b, tare = tare_a")


def fixtures():
    rows = {}
    for config in CASES:
        rows[config] = suite(config)
        require((HERE / (config + ".jsonl")).read_text() == encoded(rows[config]), config)
        require(len(rows[config]) == {"net": 376, "gross": 468}[config], config)
    return rows


def account(config, rows, pins):
    """Audit transaction identities and effects without relying on internal arrival bookkeeping."""
    pending, orders = deque(), []
    billed, batch, receipts, cancelled, commits = [], [], [], [], []
    stalls = full = 0
    for i in range(1, len(rows), 2):
        inp, pre, post = rows[i]["inputs"], pins[i-1], pins[i]
        if inp["belt_rst"]:
            require(inp["gate_rst"] and inp["belt_clk"] and inp["gate_clk"], i)
            cancelled.extend(entry[0] for entry in pending)
            pending.clear()
            batch.clear()
            orders.append([])
            billed, receipts, commits = [], [], []
            continue
        if inp["gate_clk"]:
            if pre["posted"]:
                require(pre["peak"] == billed[-1], pre)
                receipts.append(i+1)
            if pre["active"]:
                front = (pre["ticket"], pre["amount"], pre["at_end"])
                require(pending and front == pending[0], (i, front, pending))
                if inp["take"]:
                    ticket, amount, last = pending.popleft()
                    orders[-1].append(ticket)
                    batch.append(amount)
                    if last:
                        billed.append(max(batch))
                        commits.append(i+1)
                        batch.clear()
                else:
                    stalls += 1
                    for pin in ("active", "ticket", "amount", "at_end"):
                        require(pre[pin] == post[pin], (i, pin))
        if inp["belt_clk"] and pre["ready"]:
            lane = pre["ready"]
            require(lane in (1, 2) and lane == pre["grant"] and inp["valid"] & lane, pre)
            belt = "a" if lane == 1 else "b"
            mass = inp["mass_" + belt]
            charge = max(0, mass-inp["tare_" + belt]) if config == "net" else mass
            pending.append((inp["tag_" + belt], charge, int(bool(inp["last"] & lane))))
            full = max(full, len(pending))
        require(post["count"] == len(receipts) and post["peak"] == (billed[-1] if billed else 0),
                (i, post, receipts, billed))
    peaks = {"gross": [7, 140, 19, 241, 222, 220], "net": [3, 136, 0, 188, 211, 129]}
    require(orders == [[1, 2, 9], [1, 2, 7, 3, 8, 9, 4, 5, 6, 10]], orders)
    require(cancelled == [3, 4, 5] and full == 3 and stalls >= 12, (cancelled, full, stalls))
    require(not pending and not batch and billed == peaks[config] and len(receipts) == 6,
            (pending, batch, billed, receipts))
    for close, effect in zip(commits, receipts, strict=True):
        following = next(i+1 for i in range(close, len(rows)) if rows[i]["inputs"]["gate_clk"])
        require(effect == following, (close, effect, following))
    return dict(events=len(rows), delivered=orders, cancelled=cancelled, occupied=full,
                held_edges=stalls, peaks=billed, publications=commits, receipts=receipts)


def replay(cmd, engine, config, rows, *, fault=None):
    args = [*design(config), "--engine", engine, "--events", config+".jsonl"]
    options = {}
    if fault:
        signal, want, got = fault
        options = dict(code=1, error=f"E_MISMATCH: event 12 signal={signal} expected={want} actual={got} ")
    trace = list(map(json.loads, invoke(cmd, *args, **options).splitlines()))
    reference = expected(rows, engine)
    if fault:
        require(trace == reference[:11], (fault, trace[-2:]))
        return dict(event=12, phase="after", signal=signal, expected=want, actual=got)
    for i, (record, target) in enumerate(zip(trace, reference, strict=True), 1):
        require(record == target, (config, i, target, record))
    return account(config, rows, [record["after"] for record in trace[:-1]])


def capacity(cmd, case, engine, target):
    # Hold back every delivery. A startup transfer must not bypass either queue slot.
    probes = []
    for n in range(21):
        for level in (0, 1):
            inp = dict(belt_clk=level, gate_clk=level, belt_rst=int(n == 0), gate_rst=int(n == 0),
                       valid=int(n > 0), last=1, tag_a=1, tag_b=0, mass_a=17, mass_b=0,
                       tare_a=3, tare_b=0, take=0)
            probes.append(dict(inputs=inp))
    (case / "capacity.jsonl").write_text(encoded(probes))
    trace = list(map(json.loads, invoke(cmd, *design("net"), "--engine", engine,
                                        "--events", "capacity.jsonl").splitlines()))
    require(trace.pop() == dict(events=len(probes), engine=engine, status="ok", checked=0)
            and len(trace) == len(probes), "incomplete capacity sample")
    accepts = [row["event"] for row in trace[2::2] if row["after"]["ready"] == 1]
    require(accepts == [3+2*i for i in range(target)], accepts)
    return accepts


def artifacts(cmd, config):
    sorter = {fmt: invoke(cmd, *design(config), "--emit", fmt) for fmt in FORMATS}
    dispatch = invoke(cmd, *design(config, dispatch=True), "--emit", "sv")
    return dict(sorter=sorter, dispatch=dispatch)
