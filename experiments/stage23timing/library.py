"""Exercise the same N4b boundary through logical library loading, outside timed samples."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..conv.edits.session import session
from ..n4b.scale.native import budget
from ..stage7d.measure import digest
from ..timing_scale import cases
from ..timing_scale.__main__ import check, sample


def check_library(work, compiler):
    updates, expected, stats = cases(work, "n4b")
    lines = ["library Replicas {"]
    for file in updates["base"][0]["libs"]:
        module = Path(file).stem
        visibility = "export" if module in {"Bank15", "Bank16"} else "private"
        lines.append(f'    {visibility} {module} from "{file}"')
    entry = work/"replicas.xdl"
    entry.write_text("\n".join([*lines, "}", ""]))
    results = {}
    with session(work, compiler, True) as warm:
        for phase in ("edit", "failure", "repair"):
            req, source, clock = updates["failure" if phase == "failure" else "base"]
            msg = req | dict(libs=[], libraries={"systems.n4b": entry.name})
            text = "import systems.n4b as Banks\n"+source.replace("= Bank", "= Banks.Bank")
            for mode in ("cold", "warm"):
                label = "failure" if phase == "failure" else "report"
                reply, _, _ = sample(work, compiler, warm, (msg, text, clock), label, mode)
                if phase == "failure":
                    evidence = check(reply, "n4b", "candidate", mode, label, stats, expected)
                else:
                    if not reply["ok"]:
                        raise ValueError(reply["diagnostic"])
                    data = reply["artifacts"]["timing"]
                    fingerprint = sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
                    for binding in data["clock_bindings"]:
                        prefix = "systems$n4b$$"
                        if not binding["definition"].startswith(prefix):
                            raise ValueError("library identity lost at "+binding["instance"])
                        binding["definition"] = binding["definition"].removeprefix(prefix)
                    check(reply, "n4b", "candidate", "cold" if phase == "edit" else mode,
                          label, stats, expected)
                    evidence = dict(report_sha256=fingerprint, pins=len(expected))
                if results.setdefault(label, evidence) != evidence:
                    raise ValueError("cold, warm or recovered result differs")
                del reply
    return dict(compiler=digest(compiler), library=digest(entry), **results)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, required=True)
    args = cli.parse_args()
    budget()
    with TemporaryDirectory() as tmp:
        result = check_library(Path(tmp)/"n4b", args.compiler.resolve(strict=True))
    print(json.dumps(result, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
