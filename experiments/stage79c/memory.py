"""Check RSS separately with a small launcher and locate real dollar-prefixed keys."""
import argparse
import gzip
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from ..stage74 import digest
from ..stage74.report import require
from ..stage79a import PHASES
from ..stage79a.__main__ import prepare, deliver
from ..stage79b import HERE as PREV
from .report import HERE


def inspect(folder, command, role, mode, ref):
    # GNU time forks the compiler after exec. Python's working set before
    # exec can otherwise dominate the wait4 high-water mark.
    args = ["/usr/bin/time", "-o", "max", "-f", "%M", *command]
    (folder/"phases.json").unlink(missing_ok=True)
    p = subprocess.run(args, capture_output=True, cwd=folder, timeout=60)
    rss = int((folder/"max").read_text().splitlines()[-1])
    require(rss > 0, "empty RSS")
    if mode == "emit":
        kind = command[-1]
        require(not p.returncode and not p.stderr and not p.stdout
                and digest(folder/kind) == ref["artifacts"][kind]["sha256"], "emit")
    elif mode == "verify":
        require(not p.returncode and not p.stderr and sha256(p.stdout).hexdigest() == ref["reply"], "verify")
    else:
        require(p.returncode == 1 and not p.stdout
                and sha256(p.stderr).hexdigest() == ref["controls"]["duplicate key"], "duplicate")
    require((folder/"phases.json").exists() == (role == "probe"), "instrumentation")
    return rss

def run(tmp, tools):
    results = {}
    baseline = json.loads(gzip.decompress((PREV/"samples.json.gz").read_bytes()))
    trial = json.loads(gzip.decompress((HERE/"samples.json.gz").read_bytes()))
    require([digest(p) for p in tools.values()] == [*baseline["binaries"], trial["binaries"][1]],
            "identity mismatch")
    for name, item in prepare(tmp, tools["base"]).items():
        folder, args, meta = item
        ref = baseline["cases"][name]
        deliver(item, name, tools["base"])
        require(meta["artifacts"] == ref["artifacts"], "stale workload")
        *outputs, mapping = PHASES[name]
        flags = ["--verify-map", mapping]
        for kind in sorted(outputs):
            flags.extend(["--verify-" + kind, kind])
        original = (folder/mapping).read_bytes()
        first = next(([n, line.split(b'":', 1)[0].strip()[1:].decode()]
                      for n, line in enumerate(original.splitlines(), 1)
                      if line.lstrip().startswith(b'"$') and b'":' in line), None)
        results[name] = dict(first_dollar=first, rss_kib={})
        for role, exe in tools.items():
            values = results[name]["rss_kib"][role] = {}
            for mode in ("emit", "verify", "duplicate"):
                suffix = flags
                if mode == "emit":
                    (folder/mapping).unlink()
                    suffix = ["--emit", mapping, "-o", mapping]
                elif mode == "duplicate":
                    (folder/mapping).write_bytes(original[:-2]+b',"format":"unknown"}\n')
                values[mode] = inspect(folder, [exe, *args, *suffix], role, mode, ref)
    return results


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--build", type=Path, required=True)
    root = cli.parse_args().build.resolve()
    with TemporaryDirectory() as tmp:
        print(json.dumps(run(Path(tmp), {k: root/k for k in ("base", "probe", "trial")}),
                         indent=2, sort_keys=True))
