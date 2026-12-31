"""Post-hoc counterfactuals. Never write to a submission or count these as responses."""
from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..stage33b.__main__ import digest
from ..stage39c import require
from ..stage45ai.hardware import FORMATS
from ..stage48ai.grade import digest as digest_text
from . import HERE, WIDTHS
from .grade import grade
from .hardware import hardware


def variants():
    plain, native = [(HERE/"answers"/("b-"+arm)/"first"/"Detect.xdl").read_text()
                     for arm in ("plain", "native")]
    hit = "symbol ? (phase == Phase.Prefix) : symbol"
    choose = "ok ? (x +% 1) : x"
    increment = "x +% (ok ? 1 : (x & 0))"
    require(native.count(hit) == native.count(choose) == 1, "changed initial expressions")
    score = native.replace(choose, increment)
    opposite = (plain.replace("cat(phase, symbol) == 5", "symbol ? (phase == 2) : symbol")
                .replace("let increment: uint[W] = hit ? 1 : 0\n        let result = cat(hit, value +% increment)",
                         "let result = cat(hit, hit ? (value +% 1) : value)"))
    return {
        "native-untyped": native.replace(choose, "x +% (ok ? 1 : 0)"),
        "native-score": score,
        "native-both": score.replace(hit, "cat(pack(phase), symbol) == 5"),
        "plain-both": opposite,
    }


def run_one(name, text, w, compiler, answers):
    task = "b-"+name.split("-")[0]
    original = answers[task]["first"]["cases"][str(w)]
    with TemporaryDirectory() as temp:
        path = Path(temp)
        source = path/"Detect.xum"
        source.write_text(text)
        record = grade(task, path, compiler, w)
        require(record["passed"] == (name != "native-untyped"), record)
        if not record["passed"]:
            require("E_TYPE: cannot infer width" in record["error"], record)
            return dict(source=digest(source), rejection=record["error"])
        for k in ("cycles", "coverage", "trace", "vectors", "state"):
            require(record[k] == original[k], "different replay")
        hw = {}
        for fmt in FORMATS:
            h = hardware(path, task, w, compiler, fmt)
            first = original["hardware"][fmt]
            require((h["trace"], h["ff"]) == (first["trace"], first["ff"]), "changed state or pins")
            hw[fmt] = {k: h[k] for k in ("trace", "source", "combinational", "ff")}
        return dict(source=digest(source), trace=record["trace"], hardware=hw)


def verify(report, comparison):
    variants_by_name = variants()
    require(variants_by_name.keys() == comparison.keys(), "changed variants")
    for name, text in variants_by_name.items():
        require(set(comparison[name]) == set(map(str, WIDTHS)), "incomplete sweep")
        for w, row in comparison[name].items():
            require(row["source"] == digest_text(text), "different control source")
            if name == "native-untyped":
                require("E_TYPE: cannot infer width" in row["rejection"], row)
                continue
            target = "b-native" if name == "plain-both" else "b-plain"
            compared = report["answers"][target]["first"]["cases"][w]
            require(row["trace"] == compared["trace"], "different simulation")
            require(set(row["hardware"]) == set(FORMATS), "incomplete hardware")
            for fmt, h in row["hardware"].items():
                reference = compared["hardware"][fmt]
                keys = ("ff", "trace") if name == "native-score" else ("ff", "trace", "combinational")
                require(all(h[k] == reference[k] for k in keys), (name, w, fmt))


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--candidate", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--report", type=Path, default=HERE/"results.json")
    parser.add_argument("--jobs", type=int, default=4)
    args = parser.parse_args()
    compiler = args.candidate.resolve(strict=True)
    report = json.loads(args.report.read_bytes())
    require(digest(compiler) == report["compilers"]["candidate"], "use the measured binary")
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        jobs = {name: {str(w): pool.submit(run_one, name, text, w, compiler, report["answers"])
                       for w in WIDTHS} for name, text in variants().items()}
        results = {name: {w: pending.result() for w, pending in work.items()} for name, work in jobs.items()}
    with args.out.open("x") as fp:
        fp.write(json.dumps(results, sort_keys=True, indent=2)+"\n")
    verify(report, results)


if __name__ == "__main__":
    main()
