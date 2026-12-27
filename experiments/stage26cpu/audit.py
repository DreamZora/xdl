"""Independent expectations derived from the ROM, RAM seed and reset contract."""
from hashlib import sha256
from struct import pack, unpack_from

from ..interrupts.bus import retired_accesses
from ..mcu.audit import _equal
from ..r5.retirement import _commit
from ..r8 import firmware as fw
from ..r8.system import words, write_history
from .project import IMAGE
from .stimulus import CUTS, SAVED

LINE = fw.DATA+0x40
ALIAS = LINE+256
NEW = (0x10203040, 0x89abcdef, 0x55aa33cc, 0x76543210)
OLD = unpack_from("<4I", fw.data(), LINE-fw.DATA)
OTHER = unpack_from("<4I", fw.data(), ALIAS-fw.DATA)
PROGRAM = words([int(s, 16) for s in IMAGE.read_text().splitlines()])


def block(op, values, address=LINE):
    return [(op, address+4*i, word) for i, word in enumerate(values)]


def expected(case):
    """Construct three distinct ledgers. A cancelled load only appears on the request side."""
    keep = NEW[:case.retained]+OLD[case.retained:]
    before = [("R", fw.WATCHDOG, 0), ("R", fw.GPIO, 0)] + block("W", NEW) + block("R", NEW)
    before += [("R", fw.GPIO, int(case.evict)*4)]
    if case.evict and not case.external:
        before.append(("R", ALIAS, OTHER[0]))
    if not case.external:
        before.append(("W", fw.WATCHDOG, 165))
    after = [("R", fw.WATCHDOG, int(not case.external))]
    if case.external:
        after.append(("R", fw.GPIO, 4))
    after += block("R", keep) + [("W", fw.RESULT, 1)]
    if case.mode == "off":
        ram = block("W", NEW) + block("R", NEW)
    else:
        ram = block("R", OLD)
        if case.evict:
            ram += block("W", NEW[:case.retained + int(case.external)])
            if not case.external:
                ram += block("R", OTHER, ALIAS)
    return before, after, ram+block("R", keep), keep


def boundary(s, pre, post):
    case = s.case
    arms = [n for n, p in enumerate(pre) if p["cfg_awvalid"] and p["cfg_awaddr"] == fw.WATCHDOG]
    _equal("watchdog arm count", len(arms), int(not case.external))
    cut = s.cut if case.external else arms[0]+65
    _equal("warm reset", [n for n, p in enumerate(pre) if p["wd_reset"]],
           [] if case.external else [cut])
    if case.external:
        _equal("reset collision", (pre[cut]["wr_fire"], pre[cut]["c_bvalid"], pre[cut]["c_bready"]),
               (int(case.retained < 4), int(case.retained == 4), 1))
    p = post[cut]
    _equal("post-reset idle", (p["retire"], p["wr_fire"], p["c_bvalid"], p["done"], p["wd_reset"],
                               p["cause"]), (0, 0, 0, 0, 0, int(not case.external)))
    _equal("stable result", [r["done"] for r in post[-32:]], [1]*32)
    return cut


def retire(pre, cut, before, after):
    """Re-decode PC, branch destinations, registers and every memory instruction."""
    regs, pc = [0]*32, fw.BASE
    epochs = [[], []]
    stores, loads, reports = [], [], []
    counts = [0, 0]
    for n, p in enumerate(pre):
        if any(p[k] for k in ("trap", "interrupt", "error", "cpu_fault", "fault", "start",
                                "ack", "push", "irq", "grant_dma")):
            raise ValueError(f"edge {n} unexpected trap, peripheral activity or failure")
        if n == cut:
            regs, pc = [0]*32, fw.BASE
            continue
        if not p["retire"]:
            if any(p[k] for k in ("rd_we", "wmask", "rmask", "csr_read", "csr_write")):
                raise ValueError(f"edge {n} writeback without retirement")
            continue
        epoch = int(n > cut)
        counts[epoch] += 1
        label = f"edge {n}"
        _equal(label+" reset or successor PC", p["pc"], pc)
        _commit(label, p, regs)
        pc = p["next_pc"]
        transfers = retired_accesses(n, p, PROGRAM, regs)
        if len(transfers) == 2:
            op, addr, _, data, _ = transfers[1]
            events = epochs[epoch]
            want = (before, after)[epoch]
            _equal(label+" retired access", [(op, addr, data)], want[len(events):len(events)+1])
            events.append((op, addr, data))
            if LINE <= addr < LINE+16:
                (stores if op == "W" else loads).append(n)
            if addr == fw.RESULT:
                reports.append(n)
    _equal("retired accesses", epochs, [before, after])
    _equal("terminal PC", pc, fw.BASE+0x70)
    return dict(retired=counts, stores=stores, loads=loads, result=reports[0])


def local(pre, cut, case, before, after):
    """Track accepted data accesses to completion on the core-facing link."""
    queue = list(before)
    if case.external:
        queue.append(("R", ALIAS, OTHER[0]))
    pending = None
    completed = []
    for n, p in enumerate(pre):
        label = f"edge {n} local"
        if n == cut:
            _equal(label+" unfinished", pending, ("R", ALIAS, OTHER[0]) if case.external else None)
            _equal(label+" unissued", queue, [])
            pending, queue = None, list(after)
            continue
        if p["local_req_valid"] and p["local_req_ready"] and not p["local_fetch"]:
            if pending or not queue:
                raise ValueError(label+" unexpected data request")
            pending = queue.pop(0)
            op, addr, word = pending
            _equal(label+" request", (p["local_addr"], p["local_write_en"], p["local_size_code"],
                   p["local_strb"]), (addr, int(op == "W"), 2, 15))
            if op == "W":
                _equal(label+" store", p["local_req_data"], word)
        if pending and p["local_rsp_valid"] and p["local_rsp_ready"]:
            op, addr, word = pending
            _equal(label+" response", (p["local_rsp_error"], p["local_rsp_data"]),
                   (0, word if op == "R" else 0))
            completed.append(n)
            pending = None
    _equal("local data outstanding", (pending, queue), (None, []))
    retirements = [n for n, p in enumerate(pre) if p["wmask"] or p["rmask"]]
    _equal("data retirement one cycle after response", retirements, [n+1 for n in completed])
    return len(completed)


def lower(pre, cut, case, ram):
    """Every RAM request goes through the bridge, a registered slot and the shared port."""
    requests = [n for n, p in enumerate(pre) if p["lower_req_valid"] and p["lower_req_ready"]
                and fw.DATA <= p["lower_addr"] < fw.DATA+1024]
    aw, ar, replies, reads, writes = [], [], [], [], []
    for i, n in enumerate(requests):
        p = pre[n]
        label = f"edge {n} bridge"
        if i >= len(ram):
            raise ValueError(label+" extra RAM transfer")
        op, addr, value = ram[i]
        _equal(label+" request", (p["lower_addr"], p["lower_fetch"], p["lower_write_en"],
               p["lower_strb"], p["lower_size_code"]), (addr, 0, int(op == "W"), 15, 2))
        a, issue, response = pre[n+1:n+4]
        if op == "W":
            aw.append(n+1)
            _equal(label+" payload", p["lower_req_data"], value)
            _equal(label+" AW/W", (a["c_awaddr"], a["c_awready"], a["c_awprot"], a["c_wready"],
                   a["c_wstrb"], a["c_wdata"]), (addr, 1, 0, 1, 15, value))
            _equal(label+" grant", (issue["grant_addr"], issue["wr_strb"], issue["wr_data"]),
                   (addr, 15, value))
            writes.append(n+2)
            if n+2 == cut:
                continue
            replies.append(n+3)
            _equal(label+" B", (response["c_bready"], response["c_bresp"]), (1, 0))
        else:
            ar.append(n+1)
            _equal(label+" AR", (a["c_araddr"], a["c_arready"], a["c_arprot"]), (addr, 1, 0))
            reads.append(n+3)
            _equal(label+" R", (response["c_rready"], response["c_rresp"], response["c_rdata"]),
                   (1, 0, value))
        _equal(label+" completion", (response["lower_rsp_valid"], response["lower_rsp_ready"],
               response["lower_rsp_error"], response["lower_rsp_data"]), (1, 1, 0, value if op == "R" else 0))
    _equal("bridge transfer count", len(requests), len(ram))
    for key, want in [("c_awvalid", aw), ("c_wvalid", aw), ("wr_fire", writes),
                      ("c_bvalid", replies), ("c_arvalid", ar), ("c_rvalid", reads)]:
        _equal(key, [n for n, p in enumerate(pre) if p[key]], want)
    if case == SAVED:
        _equal("calibrated cut points", (*writes, replies[-1]), CUTS)
    return dict(aw_w=aw, write_offers=writes, b_offers=replies, b_taken=[n for n in replies if n != cut],
                read_responses=reads)


def inspect(s, rows):
    case = s.case
    pre, post, scan = rows[:-256:2], rows[1:-256:2], rows[-256:]
    before, after, ram, keep = expected(case)
    cut = boundary(s, pre, post)
    transfers = lower(pre, cut, case, ram)
    completed = local(pre, cut, case, before, after)
    commits = retire(pre, cut, before, after)
    desired = bytearray(fw.data())
    desired[0x40:0x50] = pack("<4I", *keep)
    reset = {cut, cut+1, cut+2} if case.external else set()
    shadow, enabled = write_history(pre, reset_edges=reset)
    _equal("enabled bytes", enabled, [case.retained*4, 0])
    for name, got, want in [("writes", shadow, desired), ("RAM", words(p["probe_ram"] for p in scan), desired),
                            ("ROM", words(p["probe_rom"] for p in scan), PROGRAM)]:
        if got != want:
            offset = next(i for i, (a, b) in enumerate(zip(got, want)) if a != b)
            raise ValueError(f"{name} first mismatch at byte {offset:#x}")
    return dict(cut=cut, external=case.external, retained=case.retained, local_completed=completed,
                **commits, **transfers, after_reset=[f"{v:08x}" for v in keep],
                ram_sha256=sha256(desired).hexdigest())
