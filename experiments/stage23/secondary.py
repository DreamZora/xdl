"""Check both old and shared-literal guards on two other hierarchy shapes."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..conv.edits.session import session
from ..n4a.edits.scale import inventory
from ..n4a.edits.scale.cycles import boundary, design
from ..n4b.scale.native import budget, run
from ..r6c.edits import capacity
from ..stage7d.measure import digest


def tree(binary, legacy):
    low = 102292 if legacy else 110365
    with TemporaryDirectory() as tmp, session(Path(tmp), binary, True) as proc:
        diagnostic = boundary(Path(tmp), binary, proc, False, legacy)
    result = dict(error=diagnostic, cases=[])
    for size in (low, low+1):
        files, _, msg = design(size, False)
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            for name, text in files.items():
                (work / name).write_text(text)
            args = [binary, msg["top"], *(arg for f in msg["libs"] for arg in ("--lib", f))]
            raw, _ = run(work, [*args, "--emit", "ir"])
            ir = json.loads(raw)
        counts = inventory(ir)
        copies = counts["copies"]
        discount = sum((copies[name]-1)*sum(node["op"] == "const" for node in d["nodes"])
                       for name, d in ir["definitions"].items())
        charged = counts["records"] if legacy else counts["records"]-discount
        if (charged <= 1 << 20) != (size == low) or counts["name_bytes"] > 64 << 20:
            raise ValueError(f"wrong tree guard at {size}")
        result["cases"].append(dict(children=size, charged=charged, raw=counts["records"]))
    return result


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for key in ("base", "new", "json"):
        cli.add_argument("--"+key, type=Path, required=True)
    args = cli.parse_args()
    budget()
    reports = {}
    for key, edge in (("base", capacity.EDGE), ("new", capacity.SHARED_EDGE)):
        binary = getattr(args, key).resolve(strict=True)
        row = dict(compiler=digest(binary), tree=tree(binary, key == "base"),
                   arbitration=capacity.boundary(binary, edge))
        reports[key] = row
        for n in edge:
            with TemporaryDirectory() as tmp:
                result = capacity.probe(Path(tmp), binary, n, edge)
            row[str(n)] = dict(charged=result["records"], samples=result.get("samples", 0),
                               mismatch=result.get("exchanged"), vectors=result["vectors_sha256"])
            print(key, n, result["records"], flush=True)
    args.json.parent.mkdir(parents=True, exist_ok=True)
    args.json.write_text(json.dumps(reports, sort_keys=True, indent=2)+"\n")


if __name__ == "__main__":
    main()
