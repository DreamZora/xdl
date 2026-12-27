"""Check observable firmware, ownership, numeric results and every stored byte."""
import json
from pathlib import Path
import subprocess

from ..conv.feed import beats
from ..mcu.audit import _transactions
from ..mcu.uart import decode
from ..stage8b.system import words
from . import firmware, layout, project
from .firmware.audit import check

EXIT_EDGE = 34906
SCAN = 1024


def inputs():
    for i in range(EXIT_EDGE):
        yield dict(rst=int(not i), scan=0, scan_addr=0)
    for i in range(SCAN):
        yield dict(rst=1, scan=1, scan_addr=i)


def capture(work, compiler, args):
    path = work/"vectors.jsonl"
    path.write_text("".join(json.dumps(dict(inputs=p))+"\n" for p in inputs()))
    command = [compiler.resolve(strict=True), *args, "--sim", path.name, "--batch-size", "256"]
    rows = []
    with subprocess.Popen(command, cwd=work, stdout=subprocess.PIPE) as proc:
        try:
            for n, pins in enumerate(inputs(), 1):
                raw = proc.stdout.readline()
                if not raw:
                    raise ValueError(f"missing sample {n}")
                row = json.loads(raw)
                if row["sample"] != n:
                    raise ValueError(f"wrong sample {row['sample']} at {n}")
                for stage in ("before", "after"):
                    fields = row[stage]
                    if n == 1 and stage == "before" and fields is None:
                        continue
                    if fields.keys() != project.OUTPUTS.keys() or any(
                            type(v) is not int or not 0 <= v < 1 << project.OUTPUTS[k]
                            for k, v in fields.items()):
                        raise ValueError(f"sample {n} {stage}: invalid pin values")
                rows.append((pins, row["after"], row["before"]))
            summary = json.loads(proc.stdout.readline())
            if (proc.stdout.read() or proc.wait() or summary !=
                    dict(engine="interpreter", status="ok", samples=len(rows), checked=0)):
                raise ValueError(f"invalid completion {summary}")
        finally:
            if proc.poll() is None:
                proc.kill()
    return rows


def jobs(rows):
    """The single-master fabric presents AW and W together. Check data at both boundaries."""
    cases = layout.JOBS
    tasks = []
    active = None
    held = None
    response_due = False
    last_response = None
    for n, (_, post, pre) in enumerate(rows[1:], 2):
        if response_due and pre["s3_rvalid"] and pre["s3_rready"]:
            last_response = n
            response_due = False
        aw = pre["s3_awvalid"] and pre["s3_awready"]
        w = pre["s3_wvalid"] and pre["s3_wready"]
        if aw != w:
            raise ValueError(f"sample {n}: unexpected split device write")
        if aw:
            offset = pre["s3_awaddr"] - layout.DEVICE
            command = pre["s3_wdata"]
            if offset == 0x100:
                if active or len(tasks) >= 2:
                    raise ValueError(f"sample {n}: overlapping jobs")
                case = cases[len(tasks)]
                active = dict(name=case.name, load=n, inputs=0, stalls=0)
                source = beats(case)
                stored = set()
                last_response = None
            if offset == 0 and command == 1:
                if not active or "start" in active:
                    raise ValueError(f"sample {n}: invalid start")
                active["start"] = n
            if offset == 0 and command == 2:
                if not active or len(stored) != 175 or active["inputs"] != 486 or "done" not in active:
                    raise ValueError(f"sample {n}: incomplete job")
                if response_due or last_response is None or last_response >= n:
                    raise ValueError(f"sample {n}: acknowledgement before final result response")
                active.update(ack=n, results=len(stored))
                tasks.append(active)
                active = None
        if pre["s3_arvalid"] and pre["s3_arready"]:
            offset = pre["s3_araddr"] - layout.DEVICE
            if offset == 4 and post["s3_rdata"] == 2:
                if not active or len(stored) != 175 or active["last_store"]+1 >= n:
                    raise ValueError(f"sample {n}: premature completion")
                active.setdefault("done", n)
            if offset >= 1024:
                if not active or "done" not in active:
                    raise ValueError(f"sample {n}: premature result")
                if response_due:
                    raise ValueError(f"sample {n}: outstanding result response")
                active["last_read"] = n
                response_due = True
        if held and (pre["beat_valid"], pre["a_word"], pre["b_word"]) != held:
            raise ValueError(f"sample {n}: input changed under stall")
        held = None
        if not (pre["beat_valid"] or pre["store"]):
            continue
        if not active or "start" not in active or "done" in active:
            raise ValueError(f"sample {n}: unexpected engine activity")
        if pre["beat_valid"]:
            i = active["inputs"]
            if i >= len(source):
                raise ValueError(f"sample {n}: extra input {i}")
            beat = source[i]
            expected = (beat.a & (0xffffff if beat.mb == 8 else 0xffffffff),
                        beat.b & (0xff if beat.nb else 0xffffffff))
            if (pre["a_word"], pre["b_word"]) != expected:
                raise ValueError(f"sample {n} {case.name}: wrong tile ({beat.mb},{beat.nb},{beat.k})")
            if pre["beat_ready"]:
                active["inputs"] += 1
                active["last_input"] = n
            else:
                active["stalls"] += 1
                held = (1, *expected)
        if pre["store"]:
            i = pre["store_index"]
            if (i >= 175 or i in stored or pre["store_sum"] != case.sums[i] & 0xffffffff
                    or pre["store_value"] != case.quantized[i] & 255):
                raise ValueError(f"sample {n} {case.name}: wrong result {i}")
            stored.add(i)
            active["last_store"] = n
    if active or len(tasks) != 2:
        raise ValueError("missing task or acknowledgement")
    for task, limit in zip(tasks, (tasks[1]["load"], len(rows)+1), strict=True):
        layout.ownership(*(task[k] for k in ("start", "last_input", "last_store", "done",
                                             "last_read", "ack")), limit)
    return tasks


def audit(rows):
    normal = rows[:EXIT_EDGE]
    if len(rows) != EXIT_EDGE+SCAN or any(p != expected for (p, _, _), expected in
                                           zip(rows, inputs(), strict=True)):
        raise ValueError("unexpected reset or scan")
    rom, ram = words(firmware.image()), words(layout.expected())
    for i, (_, after, before) in enumerate(rows[EXIT_EDGE:]):
        for key, want in (("probe_rom", rom[i%256]), ("probe_ram", ram[i])):
            if before[key] != want or after[key] != want:
                raise ValueError(f"scan {i} {key} expected {want:#x}, got {before[key]:#x}/{after[key]:#x}")
    commits = [b for _, _, b in normal if b and b["retire"]]
    if not normal[-1][2]["retire"] or commits[-1]["pc"] != firmware.FINISH or any(
            a["fault"] for _, a, _ in normal):
        raise ValueError("unexpected exit time or CPU fault")
    tasks = jobs(normal)
    transfers = list(_transactions("m0", normal))
    expected = [t for t in transfers if layout.DEVICE <= t[1] < layout.DEVICE+4096]
    target = list(_transactions("s3", normal))
    if target != expected:
        raise ValueError("accelerator target does not match CPU transfers")
    cpu = check(commits, transfers)
    if decode(normal) != [49, 50]:
        raise ValueError("incorrect UART frames")
    return dict(cpu=cpu, jobs=tasks, exit_edge=EXIT_EDGE, scan=SCAN,
                device_transactions=len(target), uart="12")


def execute(work: Path, compiler: Path):
    ports, args = project.prepare(work)
    ports.vectors = capture(work, compiler, args)
    return ports, args, audit(ports.vectors)
