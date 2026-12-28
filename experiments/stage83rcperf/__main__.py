"""Measure installed RC1 and RC2 with a prebuilt and verified manifest."""
import json
import os
from pathlib import Path
import signal
from tempfile import TemporaryDirectory

from ..stage74 import digest, fault
from ..stage74.report import require
from ..stage79a.__main__ import prepare, deliver
from ..stage79c.edge.__main__ import collect
from ..stage79events import archived, events, write
from ..stage79events.__main__ import timeout
from ..stage82cores import private_group
from ..stage82cpu.__main__ import record
from ..stage82delivery import memory, read
from ..stage82events.__main__ import warm
from ..stage82events.inputs import prepare as fixtures
from .manifest import directories, identify, options, verify
from .measure import duplicate, interactive, peak
from .report import audit, edge


def measure(args, paths):
    require(os.geteuid() != 0, "run unprivileged")
    manifest, bins, probes = identify(paths, args.probes, args.revision)
    require(read(args.probes/"manifest.json") == manifest, "changed since build")
    expected = verify(manifest, args.revision)
    root = args.out/"shared"
    root.mkdir(parents=True)
    write(root/"manifest.json.gz", manifest)
    stamp = digest(root/"manifest.json.gz")
    check = private_group()
    signal.signal(signal.SIGALRM, timeout)
    a, b = bins["A"], bins["B"]
    with TemporaryDirectory() as folder:
        work = Path(folder)
        data = prepare(work, a)
        task = events.prepare(work, a, archived()["cases"]["r8"])
        cases = fixtures(work)
        mask = os.sched_getaffinity(0)
        try:
            os.sched_setaffinity(0, {12})
            print("Independent peaks and diagnostics", flush=True)
            with TemporaryDirectory() as tmp:
                edge_record = collect(a, b, Path(tmp))
            write(root/"edge.json.gz", edge_record)
            edge(read(root/"edge.json.gz"), expected)
            for name, item in data.items():
                for binary in (a, b):
                    deliver(item, name, binary, controls=True)
            rss = memory.measure(work, a, b, expected=expected)
            rss.update(duplicate=duplicate(data, bins), session={k: peak(work, exe, task) for k, exe in bins.items()},
                       manifest=stamp)
            (root/"rss.json").write_text(json.dumps(rss, sort_keys=True)+"\n")
        finally:
            os.sched_setaffinity(0, mask)

        def extra(cpu, check_child):
            signal.alarm(180)
            try:
                return interactive(work, data, cases, task, bins, probes, cpu, check_child)
            finally:
                signal.alarm(0)

        for i in (0, 1):
            failures = warm(work, cases, probes)
            first = {k: fault(work, [bins[k], *task["cli"]], True) for k in "AB"}
            require(first["A"] == first["B"], "different R8 first error")
            print("Starting window", i+1, flush=True)
            row = record(data, bins, check, "shared", i, extra=extra)
            row.update(manifest=stamp, binaries=[digest(a), digest(b)], cases={k: v[2] for k, v in data.items()},
                       kernel_inputs=cases, kernel_errors=failures, first=first, r8=task["identity"])
            require(all(row[k] == v for k, v in expected.items()), "changed delivery")
            require(digest(work/"input") == row["r8"]["checked"] and
                    all(digest(work/name/file) == h for name, case in cases.items()
                        for file, h in case["files"].items()), "changed inputs")
            write(root/f"{i+1}.json.gz", row)
            print("Finished window", i+1, flush=True)
    require((manifest, bins, probes) == identify(paths, args.probes, args.revision), "changed programs")
    return audit(args.out, args.revision)


if __name__ == "__main__":
    cli = options()
    cli.description = __doc__
    cli.add_argument("--out", type=Path, required=True)
    config = cli.parse_args()
    require(not config.out.exists(), "use a fresh directory")
    result = measure(config, directories(config))
    (config.out/"summary.json").write_text(json.dumps(result, indent=2, sort_keys=True)+"\n")
    print(result["verdict"], flush=True)
