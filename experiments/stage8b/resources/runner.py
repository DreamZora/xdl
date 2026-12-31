"""F18. Compare A → B → A in one V1 process and one clean build per revision."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from ...rv32.core.session import session
from ...stage5.runner import edit
from ...stage7d.check_session import request
from ...stage7d.long_session import encode
from ...stage7d.measure import digest
from ..hardware.audit import flops, mapped, module_for, state_bits
from ..hardware.runner import TARGETS, replay, synthesize
from ..storage.oracle import Case, word

A = (0x0A, 0x00, 0x3C)
B = (0x0A, 0xFF, 0x3C)
EDITS = {"depth": ((3, None), (5, None)), "image": ((3, A), (3, B))}


def observations(case, initial):
    if initial is None:
        return case.rows()
    # Check the complete image, an old-word collision and retention across reset.
    x, y, z = initial
    idle = dict(rst=0, re=1, raddr=0, we=0, waddr=1, wdata=0x55, mask=0x0F)
    steps = [(dict(rst=1), 0), ({}, x), (dict(raddr=1), y), (dict(raddr=2), z),
             (dict(raddr=1, we=1), y), (dict(rst=1), 0), (dict(raddr=1), (y & 0xF0) | 5)]
    before, rows = None, []
    for pins, expected in steps:
        after = dict(q=word(expected, 255))
        rows.append(dict(inputs=idle | pins, before=before, after=after))
        before = after
    return rows


def build(work, binary, warm, message):
    """Check rebuild, unchanged warm reuse and cold equivalence separately."""
    with session(work, binary) as cold:
        replies = [request(p, message) for p in (warm, warm, cold)]
    for i, reply in enumerate(replies):
        reused = i == 1
        if (reply["ok"] is not True or reply["top"] != "Ram"
                or reply["rebuilt"] != ([] if reused else ["Ram"])
                or reply["reused"] != (["Ram"] if reused else [])
                or encode(reply["artifacts"]) != encode(replies[0]["artifacts"])):
            raise ValueError(f"wrong invalidation or different cold/warm output at request {i}")
    return replies[0]["artifacts"]


def verify_files(work, binary, case, artifacts, image, changed):
    """Previous files are retained until all negative checks have run."""
    cmd = [binary, "ram.xum", "-P", "W=8", "-P", f"D={case.depth}"]
    if image:
        cmd += ["--image", "CODE=code.hex"]

    def check(*args, error=None):
        p = subprocess.run([*cmd, "--verify-map", "map", *args], cwd=work, env={},
                           capture_output=True, text=True, timeout=15)
        if error:
            if p.returncode != 1 or p.stdout or error not in p.stderr:
                raise ValueError(f"expected {error}: {p}")
            return p.stderr.strip()
        expected = dict(ok=True, top="Ram", verified=["map", *sorted(TARGETS)])
        if p.returncode or p.stderr or json.loads(p.stdout) != expected:
            raise ValueError(f"file verification failed: {p}")

    rejected = {}
    if changed:
        at = "9:41" if image else "1:8"
        rejected["map"] = check(error=f"ram.xum:{at}: E_STALE_MAP")
    (work / "map").write_text(encode(artifacts["netmap"]))
    options = []
    for t in TARGETS:
        verify = [f"--verify-{t}", t]
        if changed:
            rejected[t] = check(*verify, error=f"E_STALE_RTL: {t} ")
        (work / t).write_text(artifacts[t])
        options.extend(verify)
    check(*options)
    return rejected


def estimate(work, case, artifacts, initial):
    m = artifacts["netmap"]
    mem = artifacts["ir"]["memories"]["cells"]
    loc = m["definitions"]["Ram"]["memories"]["cells"]
    raw_image = digest(work / "code.hex") if initial else None
    canonical = sha256(bytes(initial)).hexdigest() if initial else None
    addr = (case.depth - 1).bit_length()
    expected = dict(width=case.width, depth=case.depth, address_width=addr,
                    image="CODE" if initial else None, initial_sha256=canonical)
    if (m["paths"] != {"Ram": "Ram"} or m["sources"] != {"ram.xum": digest(work / "ram.xum")}
            or m.get("images", {}) != (dict(CODE=raw_image) if initial else {})
            or any(record[k] != v for record in (loc, mem) for k, v in expected.items())
            or mem["read"]["mode"] != "read_old" or mem["read"]["latency"] != 1
            or mem["write"]["mask"] is None or mem["at"] != loc["source"]
            or mem["depth_at"] != loc["depth_at"] or mem["init_at"] != loc["init_at"]
            or len(loc["gates"]["words"]) != case.depth):
        raise ValueError("memory shape, inputs or source map mismatch")
    data = mem["width"] * mem["depth"]
    read = mem["width"] * mem["read"]["latency"]
    return dict(memory_bits=data, address_bits=addr, read_ports=1, write_ports=1,
                read_register_bits=read, state_bits=data + read)


def inventory(work, case, target, summary):
    raw = json.loads((work / "raw.json").read_text())["modules"]
    cells = module_for(case, raw)["cells"].values()
    kinds = summary["raw_cells"]
    ff = sum(count for kind, count in kinds.items() if "DFF" in kind.upper())
    if any("LATCH" in kind.upper() for kind in kinds):
        raise ValueError("unexpected latch")
    # The hardware audit has checked the size and 1R1W of each $mem_v2.
    banks = kinds["$mem_v2"]
    if banks != int(target != "gates"):
        raise ValueError("unexpected bank count")
    data = banks * case.width * case.depth
    flat = json.loads((work / "mapped.json").read_text())["modules"]
    post = mapped(module_for(case, flat))
    if post != summary["mapped"] or data + flops(cells) != state_bits(case):
        raise ValueError("inconsistent synthesis or storage accounting")
    return dict(raw_memory_bits=data, raw_read_ports=banks, raw_write_ports=banks,
                raw_flops=flops(cells), raw_comb_cells=len(cells) - ff - banks,
                mapped_flops=post["flops"], mapped_comb_cells=post["cells"] - post["flops"],
                mapped_flop_error=post["flops"] - state_bits(case))


def measure(work, binary, warm, depth, initial, changed):
    case = Case("read_old", 8, depth)
    message = dict(version=1, top="ram.xum", params=case.params, emit=["ir", "netmap", *TARGETS])
    source = case.source()
    if initial:
        source = edit(source, "depth D", "depth D init CODE")
        message["images"] = dict(CODE="code.hex")
        (work / "code.hex").write_text("".join(f"{v:02x}\n" for v in initial))
    (work / "ram.xum").write_text(source)
    artifacts = build(work, binary, warm, message)
    rejected = verify_files(work, binary, case, artifacts, initial, changed)
    m = artifacts["netmap"]
    loc = m["definitions"]["Ram"]["memories"]["cells"]
    rows = observations(case, initial)
    start = perf_counter_ns()
    estimate_bits = estimate(work, case, artifacts, initial)
    times = dict(estimate=perf_counter_ns() - start)
    counts = {}
    for target in TARGETS:
        original, summary = synthesize(work, case, target, artifacts[target], initial=initial)
        start = perf_counter_ns()
        counts[target] = inventory(work, case, target, summary)
        times[target] = perf_counter_ns() - start
        replay(work, case, rows, original, None)
    result = dict(params=case.params, images=m.get("images", {}), path="Ram.cells",
                  at={k: loc[k] for k in ("source", "depth_at", "init_at")},
                  sources=m["sources"], outputs=m["outputs"], cycles=len(rows),
                  estimate=estimate_bits, counts=counts,
                  artifacts_sha256=sha256(encode(artifacts).encode()).hexdigest())
    return result, rejected, times


def difference(previous, current):
    if previous.keys() != current.keys():
        raise ValueError("incomplete resource counters")
    return {key: current[key] - value for key, value in previous.items()}


def compare(first, second):
    if (first["sources"] != second["sources"] or first["at"] != second["at"]
            or any(first["outputs"][t]["sha256"] == second["outputs"][t]["sha256"]
                   for t in TARGETS)):
        raise ValueError("unexpected change in source or stale output digest")
    return dict(estimate=difference(first["estimate"], second["estimate"]),
                counts={t: difference(first["counts"][t], second["counts"][t]) for t in TARGETS})


def experiment(binary, edits):
    with TemporaryDirectory(prefix="xumi-resources-") as tmp:
        work = Path(tmp)
        with session(work, binary) as warm:
            snapshots = [measure(work, binary, warm, *step, changed=i > 0)
                         for i, step in enumerate((*edits, edits[0]))]
    first, second, restored = (row[0] for row in snapshots)
    if first != restored:
        raise ValueError("rollback changed artifacts or resource report")
    return dict(before=first, after=second, delta=compare(first, second),
                rejected=[row[1] for row in snapshots[1:]],
                report_ns=[row[2] for row in snapshots])
