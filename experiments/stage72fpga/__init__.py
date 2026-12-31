"""Common receipts for the R8 whole-system and peripheral release runs."""

from hashlib import sha256
import json
from pathlib import Path
import subprocess
from time import perf_counter_ns

from xumi_tools.coverage import require
from xumi_tools.project.manifest import digest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
R8 = HERE.parent / "r8"


def load(path):
    return json.loads(path.read_bytes())


def save(path, value):
    path.write_text(json.dumps(value, sort_keys=True, indent=2) + "\n")


def fingerprint(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def timed(work, name, argv, *, cwd=None, env=None):
    """Keep both streams, elapsed wall time and the largest single-process RSS."""
    prefix = work / name
    command = [str(arg) for arg in argv]
    info = dict(argv=command, cwd=str(cwd or ROOT))
    save(prefix.with_suffix(".json"), info)
    rss = prefix.with_suffix(".rss")
    with prefix.with_suffix(".stdout").open("wb") as stdout, prefix.with_suffix(".stderr").open("wb") as stderr:
        start = perf_counter_ns()
        result = subprocess.run(["/usr/bin/time", "-o", rss, "-f", "%M", *command],
                                cwd=cwd or ROOT, env=env, stdout=stdout, stderr=stderr,
                                timeout=3600)
        cost = dict(elapsed_ns=perf_counter_ns()-start, peak_kib=int(rss.read_text().splitlines()[-1]))
    save(prefix.with_suffix(".json"), dict(info, status=result.returncode, **cost))
    require(result.returncode == 0, f"{name} failed, see {prefix}.stderr")
    return cost


def size(mapping):
    """Count expanded source state, including implicit synchronizer and release stages."""
    counts = dict(instances=len(mapping["paths"]), definitions=len(mapping["definitions"]),
                  registers=0, synchronizers=0, release=0, ram=0, rom=0)
    roles = dict(reg="registers", sync_level="synchronizers", sync_meta="synchronizers", release="release")
    for name in mapping["paths"].values():
        definition = mapping["definitions"][name]
        for group in ("signals", "generated"):
            for field in definition[group].values():
                if field["role"] in roles:
                    counts[roles[field["role"]]] += field["msb"] - field["lsb"] + 1
        for memory in definition.get("memories", {}).values():
            require(memory["read"]["mode"] == "read_now", "unaccounted registered read")
            counts[memory["kind"]] += memory["width"] * memory["depth"]
    counts["register_bits"] = counts["registers"] + counts["synchronizers"] + counts["release"]
    require((counts["ram"], counts["rom"], counts["synchronizers"], counts["release"])
            == (8224, 8192, 18, 4), "different R8 state")
    return counts
