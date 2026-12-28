"""Check normal binaries and sample diagnostic builds separately."""
import argparse
import gzip
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from ..stage74 import digest, fixtures, run
from ..stage74.report import require
from . import BASE, FORMATS, HERE, OPTIONS, PHASES, SYSTEMS, TRIAL, edges


def collect(work):
    builds = {s: work / s / "target/release/xdl" for s in
              ("base", "trial", "base-probe", "trial-probe")}
    programs = {role: digest(path) for role, path in builds.items()}
    require(programs["base"] == BASE and programs["trial"] == TRIAL, "unexpected build")
    result = dict(programs=programs, mutations=edges.check([builds["base"], builds["trial"]]),
                  systems={})
    raw = HERE.parent / "stage83legacy/rc2/runs/runs.json.gz"
    archive = json.loads(gzip.decompress(raw.read_bytes()))
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        for name, case, args, meta, *_ in fixtures(root, builds["base"]):
            if name not in SYSTEMS:
                continue
            # Freeze the generated directory name in source comments without
            # changing any source bytes or their nesting relative to the outputs.
            original = Path(case["top"]).parent
            fixed = root / "systems-stage88a0" / name
            shutil.copytree(original, fixed)
            opts = [s.replace(str(original), str(fixed)) for s in args]
            frozen = archive["cases"][name]
            require(meta == frozen["input"], name)
            item = dict(files={}, receipt={}, peak_kib={}, profile={})
            for role in ("base", "trial"):
                cmd = [builds[role], *opts]
                for fmt in [*FORMATS, "netmap"]:
                    path = root / fmt
                    path.unlink(missing_ok=True)
                    out, err, _, peak = run([*cmd, "--emit", fmt, "-o", fmt], root)
                    stamp = dict(bytes=path.stat().st_size, sha256=digest(path))
                    require(not out and not err and item["files"].setdefault(fmt, stamp) == stamp
                            and stamp["bytes"] == frozen["files"][fmt]["bytes"], fmt)
                reply, err, _, verify = run([*cmd, *OPTIONS], root)
                expected = dict(ok=True, top=SYSTEMS[name], verified=["map", *FORMATS])
                require(not err and json.loads(reply) == expected, name)
                item["receipt"][role] = reply.decode()
                item["peak_kib"][role] = dict(netmap=peak, verify=verify)
                # /proc instrumentation is diagnostic only. No latency comparison.
                out, readings, _, _ = run([builds[role + "-probe"], *opts, *OPTIONS], root)
                require(reply == out, name)
                rows = [line.split() for line in readings.decode().splitlines()]
                require([key for key, _, _ in rows] == PHASES, "phase order")
                item["profile"][role] = {k: [int(x), int(y)] for k, x, y in rows}
            require(len(set(item["receipt"].values())) == 1, name)
            result["systems"][name] = item
            print(name, item["peak_kib"], flush=True)
    require(result["systems"].keys() == SYSTEMS.keys(), "missing system")
    require(programs == {role: digest(path) for role, path in builds.items()}, "changed binary")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    result = collect(args.work.resolve())
    with args.out.open("x") as out:
        json.dump(result, out, sort_keys=True, indent=2)
        out.write("\n")


if __name__ == "__main__":
    main()
