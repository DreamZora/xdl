"""Join the separately verified RC reports. Do not infer test coverage from a version string."""
import argparse
import gzip
import json
from pathlib import Path

from .__main__ import package, collect, exact
from .matrix import check_matrix
from ..stage72 import digest, encode, require


def join(work, replica, baseline, matrix_path):
    meta = package(work)
    old = package(baseline)
    require(meta["channel"] == "release-candidate" and old["channel"] == "engineering-preview",
            "release channels")
    require(work.resolve() != replica.resolve() and package(replica) == meta, "replica")
    return reconcile(work, meta, old, matrix_path)


def reconcile(work, meta, old, matrix_path):
    """Verify the reports separately from verification of the installed binaries."""
    result = collect(work, meta)
    hashes = result["reports"]
    sha, ref = meta["compiler"], old["compiler"]

    def read(key, path):
        raw = path.read_bytes()
        hashes[key] = digest(raw)
        return json.loads(gzip.decompress(raw) if path.suffix == ".gz" else raw)

    matrix = read("matrix", matrix_path)
    check_matrix(meta, hashes["f45"], matrix, f45=(work / "f45.json").read_bytes())
    answers = read("edit_trials", work / "edits/results.json")
    require(answers["programs"] == dict(baseline=ref, candidate=sha), "edit identity")
    exact(answers["cases"], "A B C D", "independent edit tasks")
    for name, target in (("v1", sha), ("v1-repeat", ref)):
        summary = read(name, work / name / "summary.json")
        require(summary["complete"] and summary["rounds"] == 101 and summary["edits"] >= 1000
                and summary["compilers"] == dict(candidate=target, reference=ref)
                and summary["samples_sha256"] == digest((work / name / "samples.json.gz").read_bytes()),
                "continuous edits")
    perf = read("performance", work / "perf/runs.json.gz")
    require(perf["tools"]["base"]["compiler"] == ref and perf["tools"]["test"]["compiler"] == sha
            and perf["rounds"] >= 7 and len(perf["cases"]) == 14, "performance")
    support = read("support", work / "perf/support.json.gz")
    for kind, compiler in (("base", ref), ("test", sha)):
        require(support["maps"][kind] == compiler, "map verification")
        exact(support["reports"][kind], "area full probe", "performance coverage")
    libs = read("stdlib", work / "stdlib/results.json")
    require(libs["short"] is False and libs["programs"] ==
            dict(baseline=ref, compiler=sha, orc=matrix["hashes"]["jit"]), "library identity")
    exact(libs["suites"], "narrow_fix round3.batches stage13 stage22 stage46a stage46b stage46c "
          "stage46d stage46e stage46g stage46h stage46i stage48e stage62flow", "library suites")
    migration = read("upgrade", work / "upgrade/results.json")
    require(migration["preflight"] is False, "preflight only")
    for kind, expected in (("new", meta), ("old", old)):
        kit = migration["kits"][kind]
        require(all(kit[k] == expected[k] for k in ("compiler", "commit", "trial")), kind)
    exact(migration["phases"], "baseline upgrade fresh rollback", "migration")
    for phase, row in migration["phases"].items():
        require(row["compiler"] == (ref if phase in ("baseline", "rollback") else sha), phase)
    result["baseline"] = old
    return result


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for key in ("work", "replica", "baseline", "matrix"):
        cli.add_argument(key, type=Path)
    args = cli.parse_args()
    print(encode(join(args.work, args.replica, args.baseline, args.matrix)).decode(), end="")


if __name__ == "__main__":
    main()
