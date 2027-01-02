"""Exercise the base-runtime CLI or a fully static ORC build in an isolated project."""
import argparse
import json
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory

from ..stage7d.engine_errors import complete, lines, observations
from ..stage72 import require
from ..stage103.delivery import PUBLIC as LEGACY, SHIPPED
from ..stage103.delivery.isolate import DESIGNS, playback, standard
from ..stage111.cases import Workload

# Export names are scoped: a short-name set loses both FIFOs and arbiters.
PUBLIC = {
    **LEGACY,
    "std.coding": [*LEGACY["std.coding"], "binary_to_gray", "gray_to_binary", "pop_count", "priority_encoder"],
    "std.flow": [*LEGACY["std.flow"], "broadcast", "join", "merge"],
    "std.memory": ["multi_read"],
    "std.numeric": [*LEGACY["std.numeric"], "magnitude", "sat_add", "sum_tree"],
    "std.stream": ["arbitrate", "broadcast", "crossing", "cut", "fifo", "gather", "group_arbiter",
                   "join_many", "merge", "pipeline", "ram_fifo", "reorder", "repack", "route",
                   "scatter", "slot"],
}
MEMBERS = {f"{key}.{name}" for key, exports in PUBLIC.items() for name in exports}
CASES = {
    **DESIGNS,
    "position_log": (
        "position_log", 10, {"coding", "flow"},
        {"input_word": "gray_to_binary", "readers": "broadcast", "output_code": "binary_to_gray"},
        dict(clk=1, rst=1, valid=1, code=8, offset=7, ready_binary=1, ready_gray=1),
        dict(ready=1, valid_binary=1, position=8, valid_gray=1, corrected=8),
    ),
    "alert_log": (
        "alert_log", 13, {"coding", "flow", "memory", "numeric"},
        {"arb": "merge", "pair": "join", "total": "pop_count", "first": "priority_encoder",
         "reading": "magnitude", "logbook": "multi_read",
         **{f"logbook.{name}$gen${i}": module for i in (0, 1)
            for name, module in (("copy", "read_copy"), ("bypass", "forward_mask"))}},
        dict(clk=1, rst=1, valid_a=1, mask_a=8, valid_b=1, mask_b=8, valid_sample=1,
             sample=8, consume=1, read_enable=2, addresses=6),
        dict(ready_a=1, ready_b=1, ready_sample=1, offered=1, count=4,
             index=3, write_request=1, readings=16),
    ),
    "quota": (
        "quota", 8, {"numeric"}, {"batch": "sum_tree", "add": "sat_add"},
        dict(clk=1, rst=1, clear=1, grants=3, requests=12),
        dict(offered=6, used=6, exceeded=1),
    ),
    "transport": (
        "transport", 58, {"stream"}, {"make": "gather", "path": "crossing", "split": "scatter"},
        dict(clk_src=1, clk_dst=1, rst=1, src_valid=1, src_data=5, dst_ready=1),
        dict(src_ready=1, dst_valid=1, dst_data=5),
    ),
    "group_mux": (
        "group_mux", 12, {"stream"}, {"select": "group_arbiter"},
        dict(clk=1, rst=1, words=16, valid=2, last=2, take=1),
        dict(accepted=2, grant=2, data=8, active=1, tail=1),
    ),
    "inspection": (
        "inspection", 11, {"stream"},
        {"select": "arbitrate", "place": "route", "batch": "join_many"},
        dict(clk=1, rst=1, reports=15, present=3, take=1),
        dict(accepted=3, miss=1, complete=1, frame=15),
    ),
    "retirement": (
        "retirement", 13, {"stream"}, {"window": "reorder"},
        dict(clk=1, rst=1, issue=1, reply=1, tag=2, response=5, take=1),
        dict(available=2, waiting=2, can_issue=1, ticket=2, rejected=1, complete=1, retired=2, result=5),
    ),
    "packetizer": (
        "packetizer", 18, {"stream"},
        {"packer": "repack", "link": "cut", "link.spill": "cut_stage",
         "link.front": "cut_stage", "queue": "ram_fifo"},
        dict(clk=1, rst=1, src_data=24, src_keep=3, src_last=1, src_valid=1, dst_ready=1),
        dict(src_ready=1, dst_valid=1, dst_data=16, dst_keep=2, dst_last=1, used=2),
    ),
    "dispatch": (
        "dispatch", 9, {"stream"},
        {"select": "merge", "buffer": "slot", "queue": "fifo", "path": "pipeline", "fork": "broadcast",
         "buffer.buffer": "stage", **{f"path.lane$gen${i}": "stage" for i in range(2)},
         **{f"queue.bank$gen${i}": "fifo_cell" for i in range(3)}},
        dict(clk=1, rst=1, stop=2, service_data=10, service_valid=1,
             maintenance_data=10, maintenance_valid=1, apply_ready=1, audit_ready=1),
        dict(service_ready=1, maintenance_ready=1, apply_valid=1, apply_data=10,
             audit_valid=1, audit_data=10, from_maintenance=1, used=2),
    ),
}
RUNTIME = ("libgcc_s.so.1", "libc.so.6", "libm.so.6", "ld-linux-x86-64.so.2")

# Match the syscall itself, not a path inside another program's argv. Quoted
# arguments can contain parentheses and escaped quotes, including truncated argv.
_EXECVE = re.compile(
    r'execve\("([^"]+)", \[(?:[^()"\r\n]|"(?:\\.|[^"\\])*")*\], '
    r'(?:NULL|0x[0-9a-fA-F]+(?: /\* [0-9]+ vars? \*/)?)\)[ \t]+= 0'
)


def trace_launches(text):
    """Count complete bwrap -> /xumi chains, including split strace -f records."""
    expected = (shutil.which("bwrap"), "/xumi")
    require(text, "empty exec trace")
    require(text.endswith("\n"), "truncated exec trace")
    lines = iter(enumerate(text[:-1].split("\n"), 1))
    events = 0
    for number, line in lines:
        fields = re.fullmatch(r" *([1-9][0-9]*)[ \t]+(.*)", line)
        require(fields, f"line {number}: missing PID: {line!r}")
        pid, call = fields.groups()
        marker = " <unfinished ...>"
        if call.startswith("execve(") and call.endswith(marker):
            _, tail = next(lines, (None, ""))
            resumed = re.fullmatch(rf" *{pid}[ \t]+<\.\.\. execve resumed>(.*)", tail)
            require(resumed, f"line {number}: expected execve resumption for PID {pid}: {tail!r}")
            call = call.removesuffix(marker) + resumed[1]
        program = expected[events % 2]
        match = _EXECVE.fullmatch(call)
        require(match and match[1] == program,
                f"line {number}: expected successful execve of {program}: {call!r}")
        events += 1
    require(events % 2 == 0, "missing /xumi after bwrap")
    return events // 2


def _record_launch(trace, start, args, status, stderr=b""):
    # The catalog, examples and ORC history share the log, but never one invocation.
    with trace.open("rb") as stream:
        stream.seek(start)
        raw = stream.read().decode("utf-8", "surrogateescape")
    entry = dict(offset=start, args=list(map(str, args)), status=status, raw=raw)
    try:
        if status is None:
            entry["error"] = "strace did not start or timed out"
            return  # Preserve the original subprocess exception.
        count = trace_launches(raw)
        require(count == 1, f"expected one exec chain, found {count}")
    except ValueError as exc:
        entry["error"] = str(exc)
        raise ValueError(f"{trace} at byte {start}, {args}: {exc}; stderr: {stderr[:500]!r}") from exc
    finally:
        with trace.with_suffix(".jsonl").open("a", encoding="utf-8") as log:
            log.write(json.dumps(entry) + "\n")


def isolated_run(root, compiler, *, runtime=RUNTIME, trace=None):
    prefix = ["bwrap", "--die-with-parent", "--unshare-all", "--clearenv"]
    for name in runtime:
        path = Path("/lib/x86_64-linux-gnu") / name
        dest = "/lib64" if name.startswith("ld-") else "/lib/x86_64-linux-gnu"
        prefix += ["--ro-bind", path.resolve(strict=True), f"{dest}/{name}"]
    prefix += ["--ro-bind", compiler, "/xumi", "--ro-bind", root, "/project",
               "--chdir", "/project", "/xumi"]

    if trace is not None:
        trace.touch(exist_ok=True)
        prefix = ["strace", "-f", "-qq", "-A", "-e", "trace=execve,execveat",
                  "-e", "signal=none", "-o", trace, *prefix]

    def run(*args, data=b"", error=None, status=0, empty_stdout=False):
        if trace is not None:
            start = trace.stat().st_size
        try:
            result = subprocess.run([*prefix, *args], input=data, capture_output=True, timeout=60)
        except (OSError, subprocess.TimeoutExpired):
            if trace is not None:
                _record_launch(trace, start, args, None)
            raise
        if trace is not None:
            _record_launch(trace, start, args, result.returncode, result.stderr)
        if error is not None:
            if result.returncode != 1 or error.encode() not in result.stderr or result.stdout:
                raise ValueError((args, result))
        elif result.returncode != status or result.stderr or (not result.stdout) != empty_stdout:
            raise ValueError((args, result.returncode, result.stderr[:500]))
        return result.stdout

    return run


def check_orc(run, top, stem, rows, mode):
    cmd = (f"examples/std/{top}.xum", "--library-root", "stdlib", "--engine", "orc",
           "--" + mode, f"examples/std/{stem}.jsonl")
    require(run(*cmd) == complete(observations(rows, mode), "orc", mode),
            f"{top}: ORC output differs from the expected trace")
    return len(rows)


def wide_jobs(short, bits):
    # Payloads are opaque to the arbitration, queue and broadcast. Keep the
    # original handshakes but mark both jobs above bit 63 and set distinct opcodes.
    jobs = {0: 0, 13: (1 << (bits - 1)) | (1 << 65) | 13, 5: (1 << (bits - 2)) | (1 << 64) | 5}
    rows = list(map(json.loads, short.splitlines()))
    for row in rows:
        for pins in row.values():
            for pin in pins:
                if pin.endswith("_data"):
                    pins[pin] = jobs[pins[pin]]
    return rows


def check_wide(root, run, engine):
    source = "examples/std/dispatch.xum"
    good = "examples/std/dispatch512.jsonl"
    bad = "examples/std/dispatch512_fault.jsonl"
    short = (root / "examples/std/dispatch.jsonl").read_bytes()
    cmd = (source, "--library-root", "stdlib", "--engine", engine)
    # Two opcode bits and three tag bits accompany the W-bit signed delta.
    boundary = wide_jobs(short, 129)
    require(run(*cmd, "-P", "W=124", "--sim", "-", data=lines(boundary))
            == complete(observations(boundary), engine, "sim"), "129-bit dispatch")
    rows = wide_jobs(short, 512)
    expected = complete(observations(rows), engine, "sim")
    require(run(*cmd, "-P", "W=507", "--sim", good) == expected, "512-bit dispatch")

    call = dict(version=1, top=source, library_roots=["stdlib"], engine=engine,
                params={"W": 507}, sim=good)
    data = lines([call, dict(call, sim=bad), call])
    cold, failed, repaired = map(json.loads, run("--session-v1", data=data, status=1).splitlines())
    trace = list(map(json.loads, expected.splitlines()))
    for reply, hit in ((cold, False), (repaired, True)):
        require(reply["ok"] and reply["plan_reused"] is hit and reply["trace"] == trace,
                "512-bit plan or replay mismatch")
    actual = rows[6]["expect"]["audit_data"]
    diag = failed["diagnostic"]
    require(not failed["ok"] and failed["trace"] == trace[:6] and diag["code"] == "E_MISMATCH"
            and diag["event"] == dict(kind="sample", index=7, phase="after", signal="audit_data",
                                      inputs=rows[6]["inputs"], actual=actual, expected=actual ^ (1 << 511))
            and diag["secondary"]["file"] == bad and diag["secondary"]["line"] == 7, diag)
    return dict(engine=engine, widths=[129, 512], samples_per_width=len(rows),
                fault_bit=511, first_error=7, recovered=repaired["plan_reused"])


def check_history(root, compiler, *, trace=None):
    """Exercise a large kernel, the first error and recovery in one isolated JIT."""
    task = Workload(root / "history", "history")
    run = isolated_run(task.path, compiler, runtime=(), trace=trace)
    calls = task.calls["orc"]
    fault = json.dumps(task.bad | {"engine": "orc"}).encode() + b"\n"
    requests = calls["source"][0] + calls["first"][0] + calls["long"][0] + fault + calls["reuse"][0]
    # One deliberately failed request makes the process exit nonzero even after recovery.
    source, first, long, failed, repaired = run(
        "--session-v1", data=requests, status=1).splitlines(keepends=True)
    for key, actual in (("source", source), ("first", first), ("long", long), ("reuse", repaired)):
        require(actual == calls[key][1], f"history: unexpected {key} reply")
    task.verify_fault(json.loads(failed))
    return dict(checked=json.loads(long)["trace"][-1]["checked"], first_error=task.event["index"],
                recovered=json.loads(repaired)["plan_reused"])


def example_paths(*, suffix=".xum"):
    """Use the selected revision's filenames without renaming its archived data."""
    paths = {}
    for top, (stem, *_) in CASES.items():
        # SHIPPED also specifies the immutable stage 103 release layout.
        source = f"examples/std/{top}.xdl"
        paths[f"examples/std/{top}{suffix}"] = SHIPPED.get(source, source).removesuffix(".xdl") + suffix
        trace = f"examples/std/{stem}.jsonl"
        paths[trace] = SHIPPED.get(trace, trace)
    return paths


def examples(*, suffix=".xum"):
    files = {path: Path(source).read_bytes() for path, source in example_paths(suffix=suffix).items()}
    rows = wide_jobs(files["examples/std/dispatch.jsonl"], 512)
    files["examples/std/dispatch512.jsonl"] = lines(rows)
    rows[6]["expect"]["audit_data"] ^= 1 << 511
    files["examples/std/dispatch512_fault.jsonl"] = lines(rows)
    return files


def exercise(root, compiler, *, static_orc=False, trace=None):
    """Run the installed examples and replay their actual generated files."""
    if static_orc:
        headers = subprocess.check_output(["readelf", "-W", "-l", "-d", compiler], text=True)
        require("INTERP" not in headers and "(NEEDED)" not in headers,
                "static ORC requires an ELF without an interpreter or shared libraries")
    report = {}
    orc = {}
    used = set()
    run = isolated_run(root, compiler, runtime=() if static_orc else RUNTIME, trace=trace)
    for top, (stem, _, imports, paths, *_) in CASES.items():
        mode = "events" if top == "transport" else "sim"
        rows, artifacts = standard(root, run, top, designs=CASES, mode=mode, suffix=".xum")
        if static_orc:
            orc[top] = check_orc(run, top, stem, rows, mode)
        # standard() checks the imported roots and the instantiated paths.
        # Every top-level call in these examples has a unique owner among its imports.
        for path, name in paths.items():
            if "." not in path:
                hits = {f"std.{key}.{name}" for key in imports} & MEMBERS
                require(len(hits) == 1, (top, path, name, hits))
                used.update(hits)
        report[top] = playback(top, rows, artifacts, designs=CASES)
    if static_orc:
        with TemporaryDirectory() as tmp:
            orc["history"] = check_history(Path(tmp), compiler, trace=trace)
    require(used == MEMBERS, f"unexpected or missing public modules: {used ^ MEMBERS}")
    result = dict(modules=sorted(used), designs=report,
                  wide_dispatch=check_wide(root, run, "orc" if static_orc else "interpreter"))
    if static_orc:
        result["static_orc"] = orc
    return result


def check(compiler, *, static_orc=False):
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        shutil.copytree("stdlib/std", root / "stdlib/std")
        (root / "examples/std").mkdir(parents=True)
        for name, data in examples().items():
            (root / name).write_bytes(data)
        return exercise(root, compiler, static_orc=static_orc)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--static-orc", action="store_true",
                        help="require a static ELF and run ORC without any system libraries")
    args = parser.parse_args()
    print(json.dumps(check(args.compiler.resolve(strict=True), static_orc=args.static_orc), indent=2))
