"""Generate both checked projects into a fresh directory and re-run failed updates in copies."""
import argparse
from pathlib import Path
from tempfile import mkdtemp

from xdl_tools.project import digest, encoded
from ..stage30c.measure import load
from . import HERE, MUL, PIPE, STAGES, require
from .project import verify


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xdl"))
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    folder = Path("target/stage41bind")
    folder.mkdir(parents=True, exist_ok=True)
    root = Path(mkdtemp(dir=folder, prefix="project-")).resolve()
    print(root, flush=True)
    identity = digest(args.compiler)
    cases = {}
    for stages in STAGES:
        name = f"pipe{stages}"
        cases[name] = verify(root/name, stages, args.compiler)
        print(name, cases[name]["statistics"])
    require(cases["pipe3"]["inputs"] == cases["pipe4"]["inputs"], "different stimuli")
    require(identity == digest(args.compiler), "changed executable")
    report = dict(cases=cases, compiler=identity, sources={p.name: digest(p) for p in (PIPE, MUL)})
    (root/"results.json").write_bytes(encoded(report))
    if args.compare:
        prior = load(HERE/"results.json")
        print("different compiler build", prior["compiler"] != identity)
        prior["compiler"] = identity
        require(prior == report, "different stimuli, lock, artifact or observation")


if __name__ == "__main__":
    main()
