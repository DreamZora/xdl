"""Replay the XStored migration and all public standard library suites."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path

from ..rtl_map.audit import require
from ..stage7d.measure import digest, version
from . import HERE, STD, check_catalog, contracts, fingerprint
from . import recheck, stored

TASKS = (stored.minimum, stored.numeric, stored.fabric, stored.holdout, stored.drafts)


def kit(baseline):
    """Only compare declared standard-library trees in the explicitly supplied kit."""
    root = baseline.parent / "stdlib"
    paths = ("trial.xdl", "std/*.xdl", "trial/*.xdl", "examples/*.xdl")

    def files(folder):
        return {str(p.relative_to(folder)): digest(p) for glob in paths for p in folder.glob(glob)}

    manifest = json.loads((baseline.parent / "manifest.json").read_bytes())["sha256"]
    reference = files(root)
    require(manifest["xdl"] == digest(baseline) and all(
        manifest["stdlib/" + key] == stamp for key, stamp in reference.items()), "kit digest mismatch")
    require(reference == files(STD.parent), "72 kit missing or changed library sources")
    return fingerprint(reference)


def tools(programs):
    return {k: digest(p) for k, p in programs.items()}


def inventory(programs):
    signatures = {k: check_catalog(p, p.parent if k == "baseline" else None)
                  for k, p in programs.items()}
    require(signatures["baseline"] == signatures["compiler"] == signatures["orc"], "different signatures")
    return dict(headers=fingerprint(contracts()), kit=kit(programs["baseline"]),
                signatures=signatures["compiler"])


def run(programs, out, jobs, short, candidate):
    stamps = tools(programs)
    actual = {k: version(v, "--version") for k, v in programs.items()}
    require(actual == recheck.versions(candidate), f"wrong program versions {actual}")
    public = inventory(programs)
    result = dict(programs=stamps, public=public, short=short, versions=actual)
    with ThreadPoolExecutor(max_workers=min(2, jobs)) as pool:
        calls = {task.__name__: pool.submit(stored.check, task, programs) for task in TASKS}
        result["stored"] = {name: call.result() for name, call in calls.items()}
    if not short:
        result["fft"] = recheck.fft(programs["compiler"], out)
        result["suites"] = recheck.all_suites(out, programs, stamps, jobs, candidate)
    require(stamps == tools(programs) and public == inventory(programs), "inputs changed during replay")
    return result


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--baseline", type=Path, required=True, help="xdl in the unpacked stage 72 kit")
    cli.add_argument("--compiler", type=Path, required=True)
    cli.add_argument("--orc", type=Path, required=True)
    cli.add_argument("--out", type=Path, required=True, help="new working directory")
    cli.add_argument("--jobs", type=int, default=4, choices=range(1, 9))
    cli.add_argument("--candidate-version", default=recheck.PREVIEW,
                     help="exact version of both candidate binaries (default 0.6.0)")
    cli.add_argument("--compare", action="store_true")
    cli.add_argument("--stored-only", action="store_true", help="smoke test, no acceptance decision")
    args = cli.parse_args()
    programs = {k: getattr(args, k).resolve(strict=True) for k in ("compiler", "baseline", "orc")}
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    result = run(programs, out, args.jobs, args.stored_only, args.candidate_version)
    (out / "results.json").write_text(json.dumps(result, sort_keys=True, indent=2)+"\n")
    if args.compare:
        prior = json.loads((HERE / "results.json").read_bytes())
        require(prior["versions"] == recheck.versions(recheck.PREVIEW), "unexpected preview versions")
        prior["versions"] = recheck.versions(args.candidate_version)
        prior["programs"] = result["programs"]
        if args.stored_only:
            prior["short"] = True
            del prior["fft"], prior["suites"]
        require(fingerprint(prior) == fingerprint(result), "changed stage 75 evidence")
    print("45 default signatures and XStored migration matched",
          "(stored-only)" if args.stored_only else "with all independent suites")


if __name__ == "__main__":
    main()
