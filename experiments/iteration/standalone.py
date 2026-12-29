"""Exercise the base-runtime CLI or a fully static ORC build in an isolated project."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from ..stage7d.engine_errors import complete, observations
from ..stage72 import require
from ..stage103.delivery import PUBLIC, SHIPPED
from ..stage103.delivery.isolate import DESIGNS, playback, standard
from ..stage111.cases import Workload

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
}
RUNTIME = ("libgcc_s.so.1", "libc.so.6", "libm.so.6", "ld-linux-x86-64.so.2")


def isolated_run(root, compiler, *, runtime=RUNTIME):
    prefix = ["bwrap", "--die-with-parent", "--unshare-all", "--clearenv"]
    for name in runtime:
        path = Path("/lib/x86_64-linux-gnu") / name
        dest = "/lib64" if name.startswith("ld-") else "/lib/x86_64-linux-gnu"
        prefix += ["--ro-bind", path.resolve(strict=True), f"{dest}/{name}"]
    prefix += ["--ro-bind", compiler, "/xdl", "--ro-bind", root, "/project",
               "--chdir", "/project", "/xdl"]

    def run(*args, data=b"", error=None, status=0, empty_stdout=False):
        result = subprocess.run([*prefix, *args], input=data, capture_output=True, timeout=60)
        if error is not None:
            if result.returncode != 1 or error.encode() not in result.stderr or result.stdout:
                raise ValueError((args, result))
        elif result.returncode != status or result.stderr or (not result.stdout) != empty_stdout:
            raise ValueError((args, result.returncode, result.stderr[:500]))
        return result.stdout

    return run


def check_orc(run, top, stem, rows):
    cmd = (f"examples/std/{top}.xdl", "--library-root", "stdlib", "--engine", "orc",
           "--sim", f"examples/std/{stem}.jsonl")
    if top in ("conveyor", "alert_log"):
        run(*cmd, error="E_TARGET: LLVM ORC does not support memory")
        return "E_TARGET"
    require(run(*cmd) == complete(observations(rows), "orc", "sim"),
            f"{top}: ORC output differs from the expected trace")
    return len(rows)


def check_history(root, compiler):
    """Exercise a large kernel, the first error and recovery in one isolated JIT."""
    task = Workload(root / "history", "history")
    run = isolated_run(task.path, compiler, runtime=())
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


def check(compiler, *, static_orc=False):
    if static_orc:
        headers = subprocess.check_output(["readelf", "-W", "-l", "-d", compiler], text=True)
        require("INTERP" not in headers and "(NEEDED)" not in headers,
                "static ORC requires an ELF without an interpreter or shared libraries")
    report = {}
    orc = {}
    expected = {name for group in PUBLIC.values() for name in group}
    expected.update(("gray_to_binary", "binary_to_gray", "broadcast"))
    expected.update(("join", "merge", "multi_read", "pop_count", "priority_encoder", "magnitude"))
    used = set()
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        shutil.copytree("stdlib/std", root / "stdlib/std")
        (root / "examples/std").mkdir(parents=True)
        run = isolated_run(root, compiler, runtime=() if static_orc else RUNTIME)
        for top, (stem, _, _, paths, *_) in CASES.items():
            for name in (f"{top}.xdl", f"{stem}.jsonl"):
                path = f"examples/std/{name}"
                shutil.copyfile(SHIPPED.get(path, path), root / path)
            rows, artifacts = standard(root, run, top, designs=CASES)
            if static_orc:
                orc[top] = check_orc(run, top, stem, rows)
            used.update(name for path, name in paths.items() if "." not in path)
            report[top] = playback(top, rows, artifacts, designs=CASES)
        if static_orc:
            orc["history"] = check_history(root, compiler)
    if used != expected:
        raise ValueError(f"unexpected or missing public modules: {used ^ expected}")
    result = dict(modules=sorted(used), designs=report)
    if static_orc:
        result["static_orc"] = orc
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--static-orc", action="store_true",
                        help="require a static ELF and run ORC without any system libraries")
    args = parser.parse_args()
    print(json.dumps(check(args.compiler.resolve(strict=True), static_orc=args.static_orc), indent=2))
