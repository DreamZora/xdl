"""Run one frozen N4b VVP program with a stated soft stack limit."""
import argparse
import json
import os
from pathlib import Path
import re
import resource
import shutil
import sys
from threading import Event, Thread
from time import monotonic

from xumi_tools.process import execute
from xumi_tools.process.vvp import plugins
from ..stage7d.measure import digest
from .freeze import ARCHIVES, PROFILE, require


def children(pid):
    return (Path("/proc") / pid / "task" / pid / "children").read_text().split()


# Keep a separate outer supervisor. Recreate the historical inner command,
# cwd-local filenames, merged output pipe and inherited stdin in the launcher.
LEGACY = """from pathlib import Path
import json, subprocess, sys
p = subprocess.run(("vvp", "sim"), cwd=".", text=True, stdout=subprocess.PIPE,
                   stderr=subprocess.STDOUT, timeout=10800)
Path("vvp.json").write_text(json.dumps({"returncode": p.returncode}))
sys.stdout.write(p.stdout)
sys.exit(int(p.returncode != 0))
"""


def monitor(stop, executable, data, legacy):
    # Only inspect this launcher's own supervised vvp process. VmStk denotes
    # the size of the stack mapping, not exact usage or an instruction trace.
    while not stop.wait(0.1):
        try:
            for worker in children(str(os.getpid())):
                candidates = children(worker)
                if legacy:
                    candidates = [p for launcher in candidates for p in children(launcher)]
                for child in candidates:
                    proc = Path("/proc") / child
                    if not (proc / "exe").samefile(executable):
                        continue
                    limits = (proc / "limits").read_text()
                    status = (proc / "status").read_text()
                    limit = re.search(r"^Max stack size\s+(\d+)", limits, re.M)
                    stack = re.search(r"^VmStk:\s+(\d+) kB", status, re.M)
                    if limit and stack:
                        data["limits"].add(int(limit[1]))
                        data["samples"] += 1
                        data["max_stack_map_kib"] = max(data["max_stack_map_kib"], int(stack[1]))
        except OSError:
            continue


def verify(folder, executable):
    frozen = json.loads((folder / "frozen.json").read_bytes())
    archive = json.loads(ARCHIVES[0].read_bytes())
    require(frozen["tools"], archive["tools"], "versions")
    case = archive["profiles"][PROFILE]
    trace, sv = case["trace"], case["results"]["sv"]
    require(frozen["samples"], trace["samples"], "sample count")
    expected = {"compact.v": sv["roundtrip"]["mapped"]["sha256"], "tb.v": trace["bench_sha256"],
                "trace.hex": trace["trace_sha256"], "sv/input.sv": sv["export"]["sha256"],
                "sv/netlist.v": sv["export"]["mapped_sha256"], "sim": frozen["files"]["sim"]}
    require(frozen["files"], expected, "frozen hashes")
    for file, fingerprint in expected.items():
        require(digest(folder / file), fingerprint, file)
    require(digest(executable), frozen["binaries"]["vvp"], "vvp binary")
    return frozen


def run(folder, destination, mib, legacy=False):
    path = shutil.which("vvp")
    if not path:
        raise RuntimeError("vvp is missing from PATH")
    executable = Path(path).absolute()
    frozen = verify(folder, executable)
    destination.mkdir(parents=True)
    size = mib * 1024 * 1024
    original = resource.getrlimit(resource.RLIMIT_STACK)
    observations = dict(limits=set(), samples=0, max_stack_map_kib=0)
    stop = Event()
    thread = Thread(target=monitor, args=(stop, executable, observations, legacy))
    resource.setrlimit(resource.RLIMIT_STACK, (size, original[1]))
    start = monotonic()
    thread.start()
    try:
        command = [sys.executable, "-c", LEGACY] if legacy else ["vvp", "sim"]
        files = ["sim", "trace.hex", "compact.v", "tb.v"]
        dependencies = plugins(folder / "sim")
        if legacy:
            dependencies.append(executable)
        attempt = execute(folder, *command, records=destination, inputs=files,
                          runtime_files=dependencies, sample_resources=not legacy,
                          outputs=["vvp.json"] if legacy else [],
                          expected_stdout=f"PASS {frozen['samples']}", timeout=900)
    finally:
        stop.set()
        thread.join()
        resource.setrlimit(resource.RLIMIT_STACK, original)
    observations["limits"] = sorted(observations["limits"])
    request = json.loads((attempt.directory / "request.json").read_bytes())
    require(request["inputs"], {key: frozen["files"][key] for key in files}, "inputs")
    code = attempt.report["returncode"]
    if legacy:
        output = attempt.directory / "work/vvp.json"
        code = json.loads(output.read_bytes())["returncode"] if output.is_file() else None
    else:
        require(request["executables"], {str(executable): frozen["binaries"]["vvp"]}, "executable")
    result = dict(stack_mib=mib, process=attempt.report, sampled=observations,
                  legacy_pipe=legacy, vvp_returncode=code,
                  stdout=attempt.log("stdout")[:256], stderr=attempt.log("stderr")[:256],
                  elapsed_seconds=round(monotonic()-start, 3), inputs=request["inputs"])
    (destination / "run.json").write_text(json.dumps(result, sort_keys=True, indent=2) + "\n")
    print(json.dumps(result), flush=True)
    require(attempt.report["stack_bytes"][0], size, "supervisor stack limit")
    if attempt.status != "ok":
        raise RuntimeError(f"{attempt.status}, see {attempt.directory}")
    require(code, 0, "vvp return code")
    require(observations["limits"], [size], "observed vvp stack limit")
    verify(folder, executable)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--frozen", type=Path, required=True)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--stack-mib", type=int, choices=(8, 128), required=True)
    cli.add_argument("--legacy-pipe", action="store_true")
    args = cli.parse_args()
    run(args.frozen, args.out, args.stack_mib, args.legacy_pipe)
