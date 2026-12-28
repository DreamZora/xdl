"""Keep replay boundaries independent and validate every returned byte."""
import ctypes
import json
import os
from pathlib import Path
import select
import subprocess
from tempfile import TemporaryFile
from time import clock_gettime_ns, perf_counter_ns as now

from ..stage74 import digest, encoded, expect, launch, sources, stop
from ..stage74.report import require
from ..stage74edits import sha
from ..stage74edits.measure import memory
from ..stage74probe.verify import KEYS, timings
from ..stage74systems import build

EXTRA = {"kernel_cpu_ns", "event_ns", "event_cpu_ns", "copy_ns", "copy_cpu_ns"}


def prepare(work, exe, frozen):
    case = build(work, exe)["r8"]
    lines = [json.dumps(r, separators=(",", ":")).encode()+b"\n" for r in case.pop("rows")]
    want = expect(lines, True)
    (work/"input").write_bytes(b"".join(lines))
    (work/"one.jsonl").write_bytes(lines[0])
    (work/"case").write_bytes(encoded(case))
    inputs = dict(**sources(case), rows=len(lines), checked=digest(work/"input"),
                  trace=sha(want), bytes=len(want))
    require(inputs == frozen["input"], "R8 source, input or observation changed")
    cli = [case["top"]]
    for lib in case["libs"]:
        cli.extend(["--lib", lib])
    for k, p in case["images"].items():
        cli.extend(["--image", k+"="+p])

    def exchange(name, expected):
        return encoded(dict(case, version=1, events=name)), b"[" + expected[:-1].replace(b"\n", b",") + b"]}\n"

    return dict(cli=cli, one=exchange("one.jsonl", expect(lines[:1], True)),
                full=exchange("input", want), want=want, identity=inputs)


def scheduling(proc):
    path = Path("/proc")/str(proc.pid)
    cpu = int((path/"stat").read_text().split(") ")[1].split()[36])
    wait = int((path/"schedstat").read_text().split()[1])
    require(os.sched_getaffinity(proc.pid) == os.sched_getaffinity(0), "wrong child affinity")
    return cpu, wait


def validate_phases(values, detailed):
    require(set(values) == (KEYS | EXTRA if detailed else KEYS)
            and all(type(n) is int and n > 0 for n in values.values()), "wrong timing fields")
    timings(json.dumps({k: values[k] for k in KEYS}))
    if detailed:
        require(values["event_cpu_ns"]+values["copy_cpu_ns"] <= values["kernel_cpu_ns"]
                and values["event_ns"]+values["copy_ns"] <= values["kernel_ns"], "overlapping phases")


def probe(work, binary, expected, detailed):
    with TemporaryFile() as out, TemporaryFile() as err:
        start = now()
        with subprocess.Popen([binary, "case", "input"], cwd=work, stdout=out, stderr=err) as child:
            fd = os.pidfd_open(child.pid)
            try:
                poll = select.poll()
                poll.register(fd, select.POLLIN)
                if not poll.poll(30000):
                    child.kill()
                    raise TimeoutError(binary)
                wall = now()-start
                cpu, wait = scheduling(child)
                _, code, usage = os.wait4(child.pid, 0)
                child.returncode = os.waitstatus_to_exitcode(code)
                out.seek(0)
                err.seek(0)
                require(child.returncode == 0 and out.read() == expected, "R8 probe reply changed")
                phases = json.loads(err.read())
                validate_phases(phases, detailed)
                return dict(wall_ns=wall, cpu=cpu, wait_ns=wait, rss=usage.ru_maxrss,
                            cpu_ns=round(1e9*(usage.ru_utime+usage.ru_stime)), phases=phases)
            finally:
                os.close(fd)


def channel(proc, pair, reused, clock):
    message, trace = pair
    cpu, wait = scheduling(proc)
    t0 = clock_gettime_ns(clock)
    start = now()
    proc.stdin.write(message)
    proc.stdin.flush()
    sent = now()
    first = proc.stdout.read(1)
    received = now()
    raw = first+proc.stdout.readline()
    end = now()
    t1 = clock_gettime_ns(clock)
    header, sep, body = raw.partition(b',"trace":')
    require(sep and body == trace, "changed R8 V1 trace")
    reply = json.loads(header+b"}")
    require(reply["version"] == 1 and reply["ok"] is True and reply["plan_reused"] is reused
            and bool(reply["rebuilt"]) != reused and bool(reply["reused"]) == reused, "R8 plan reuse")
    validated = now()
    cpu_end, wait_end = scheduling(proc)
    if len(os.sched_getaffinity(0)) == 1:  # Exclude unpinned page warm-up.
        require(cpu == cpu_end, "V1 migrated")
    return dict(cpu=cpu, wall_ns=end-start, send_ns=sent-start, initial_ns=received-sent,
                receive_ns=end-received, validate_ns=validated-end, checked_ns=validated-start,
                wait_ns=wait_end-wait, cpu_ns=t1-t0, rss=memory(proc)[1],
                request=len(message), reply=len(raw), checksum=sha(raw))


def sample(work, tools, task):
    exe, original, detailed = tools
    ordinary = probe(work, original, task["want"], False)
    split = probe(work, detailed, task["want"], True)
    process = launch(work, [exe, "--session-v1"])
    try:
        clock = ctypes.c_int()
        require(ctypes.CDLL(None).clock_getcpuclockid(process.pid, ctypes.byref(clock)) == 0, "child clock")
        channel(process, task["one"], False, clock.value)
        current = channel(process, task["full"], True, clock.value)
    finally:
        stop(process)
    return dict(ordinary=ordinary, split=split, session=current)
