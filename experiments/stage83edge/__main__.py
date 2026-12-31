"""Compare map generation and verification, with checks independent of the pairs."""
import argparse
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from experiments.stage79c.edge.__main__ import collect as blink, digest
from xumi_tools.coverage import require
from . import NAME, adder_source, map_cases, syntax_cases


def collect(base, trial, work):
    programs = (base, trial)
    previous = blink(base, trial, work)
    source = adder_source()
    report = dict(
        programs=previous.pop("programs"), failed=previous.pop("failed"), blink=previous,
        source=digest(source), outputs={}, cases={},
    )
    (work / NAME).write_bytes(source)

    def run(program, *options):
        result = subprocess.run(
            [program, NAME, "-P", "W=4", *options],
            cwd=work, env={}, capture_output=True, timeout=15,
        )
        return (result.returncode, result.stdout.decode(), result.stderr.decode())

    def emit(target, *options):
        name = target + ("-plain" if options else "")
        old, new = [run(p, "--emit", target, *options) for p in programs]
        require(old[0] == 0 and old[1] and not old[2], name)
        if old != new:
            report["failed"].append(dict(name=name, trial=[new[0], digest(new[1].encode()), new[2]]))
        report["outputs"][name] = digest(old[1].encode())
        return old[1]

    def verify(group, cases):
        for key, content, opts, expected in cases:
            name = group + "/" + key
            data = content.encode() if isinstance(content, str) else content
            (work / "m").write_bytes(data)
            old, new = [run(p, "--verify-map", "m", *opts) for p in programs]
            if old != new:
                report["failed"].append(dict(name=name, trial=new))
            code, stdout, stderr = old
            if isinstance(expected, list):
                ok = code == 0 and not stderr and json.loads(stdout) == dict(ok=True, top="Adder", verified=expected)
            else:
                ok = code == 1 and not stdout and expected in stderr
            if not ok:
                report["failed"].append(dict(name=name, expected=expected, actual=old))
            require(name not in report["cases"], name)
            report["cases"][name] = dict(input=digest(data), opts=opts, result=old, expected=expected)

    for fmt in ("sv", "v", "rtlil", "gates"):
        (work / fmt).write_text(emit(fmt))
    for mode in ("map", "netmap"):
        original = emit(mode)
        for fmt, item in json.loads(original)["outputs"].items():
            require(item["sha256"] == report["outputs"][fmt], f"{mode}: {fmt} digest")
        verify(mode, map_cases(mode, original, emit(mode, "--no-source-comments")))
    verify("syntax", syntax_cases())
    require(report["programs"] == [digest(p.read_bytes()) for p in programs], "program changed")
    return report


def review(result):
    require(not result["failed"], result["failed"][:5])
    # Compare all case names, input and output hashes, options and raw responses
    # against the pre-change self-pair. Only binary identities may differ.
    fixed = {k: v for k, v in result.items() if k != "programs"}
    fingerprint = digest(json.dumps(fixed, sort_keys=True).encode())
    require(fingerprint == "e02175a94192669cdb594e72a583df9b75ebc45d5dec4ab87a07b81904c13512",
            f"changed baseline: {fingerprint}")


def main():
    parser = argparse.ArgumentParser()
    for name in ("base", "trial", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        result = collect(args.base.resolve(), args.trial.resolve(), Path(tmp))
    with args.out.open("x") as archive:
        json.dump(result, archive, indent=2, ensure_ascii=False, sort_keys=True)
        archive.write("\n")
    cases = [row for group in [result, result["blink"]] for row in group["cases"].values()]
    print(len(cases), "cases,", sum(row["result"][0] == 0 for row in cases), "accepted,", result["programs"])
    review(result)


if __name__ == "__main__":
    main()
