"""Keep two additional windows for counter.session and first.fresh separate from 74."""
import argparse
import gzip
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from ..stage72 import encode, require
from ..stage74 import digest, fixtures, order, session
from ..stage74edits.measure import run
from ..stage74edits.report import write
from . import HERE, read


def collect(work, base, trial):
    earlier = read(HERE/"rc2/runs/runs.json.gz")
    ids = {k: v["compiler"] for k, v in earlier["tools"].items()}

    def verify():
        require(dict(base=digest(base), test=digest(trial)) == ids, "different binaries")

    verify()
    work.mkdir()
    for cpu in (10, 12):
        os.sched_setaffinity(0, {cpu})
        sub = work/str(cpu)
        sub.mkdir()
        with TemporaryDirectory() as tmp:
            path = Path(tmp)
            inputs = fixtures(path, base)
            name, case, _, info, want, one = next(inputs)
            require(name == "counter" and earlier["cases"][name]["input"] == info, "counter input changed")
            data = dict(cpu=cpu, tools=ids, input=info, load=os.getloadavg(), samples=[])
            for i in range(1, 13):
                for label in order(0, i):
                    exe = trial if label == "test" else base
                    ns, rss = session(path, exe, case, one, want)
                    data["samples"].append([i, label, ns, rss])
            require(digest(path/"checked.jsonl") == info["checked"], "changed trace")
            inputs.close()
            (sub/"counter.json.gz").write_bytes(gzip.compress(encode(data), mtime=0))
        print(cpu, "counter finished", flush=True)
        for pair, candidate in (("paired", trial), ("repeat", base)):
            dest = sub/pair
            dest.mkdir()
            write(dest, run(dict(reference=base, candidate=candidate), 101, cpu, dest))
            print(cpu, pair, "edits finished", flush=True)
        verify()


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for key in ("work", "base", "trial"):
        cli.add_argument(key, type=Path)
    args = cli.parse_args()
    collect(args.work.resolve(), args.base.resolve(), args.trial.resolve())
