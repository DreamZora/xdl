"""Collect strict base/trial map decoder comparisons in a private directory."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from xumi_tools.coverage import require
from . import WIDE, blink_source, cases


def digest(data):
    return sha256(data).hexdigest()


def validate(record, expected):
    code, stdout, stderr = record
    if isinstance(expected, list):
        return code == 0 and not stderr and json.loads(stdout) == dict(ok=True, top="Blink", verified=expected)
    return code == 1 and not stdout and expected in stderr


def collect(base, trial, work):
    programs = (base, trial)
    identities = [digest(p.read_bytes()) for p in programs]
    source = blink_source()
    (work / "B.xdl").write_bytes(source)
    mismatches = []
    report = dict(programs=identities, source=digest(source), outputs={}, cases={}, failed=mismatches)

    def pair(name, *args):
        items = []
        for binary in programs:
            result = subprocess.run([binary, "B.xdl", *args], cwd=work, capture_output=True, timeout=15, env={})
            items.append((result.returncode, result.stdout.decode(), result.stderr.decode()))
        if items[0] != items[1]:
            mismatches.append(dict(name=name, trial=items[1]))
        return items[0]

    def emit(kind, freq=8):
        name = f"{kind}-{freq}"
        code, data, err = pair(name, "--emit", kind, "-P", f"CLK_HZ={freq}")
        require(code == 0 and not err and data, name)
        report["outputs"][name] = digest(data.encode())
        return data

    for fmt in ("sv", "v", "rtlil", "gates"):
        (work / fmt).write_text(emit(fmt))
    for mode in ("map", "netmap"):
        ordinary, wide = emit(mode), emit(mode, WIDE)
        for text, clk in ((ordinary, 8), (wide, WIDE)):
            doc = json.loads(text)
            require(doc["format"] == ("xdl-rtl-map-v1" if mode == "map" else "xdl-netmap-v1")
                    and doc["timing"]["parameters"]["CLK_HZ"] == clk, mode)
        for key, text, opts, expected in cases(mode, ordinary, wide):
            name = f"{mode}/{key}"
            (work / "m").write_text(text)
            params = [] if "-P" in opts else ["-P", "CLK_HZ=8"]
            response = pair(name, *params, "--verify-map", "m", *opts)
            require(name not in report["cases"], name)
            if not validate(response, expected):
                mismatches.append(dict(name=name, expected=expected, actual=response))
            report["cases"][name] = dict(input=digest(text.encode()), opts=opts, result=response, expected=expected)
    require(identities == [digest(p.read_bytes()) for p in programs], "program changed")
    return report


def main():
    p = argparse.ArgumentParser()
    for name in ("base", "trial", "out"):
        p.add_argument("--" + name, type=Path, required=True)
    args = p.parse_args()
    with TemporaryDirectory() as temp:
        report = collect(args.base.resolve(), args.trial.resolve(), Path(temp))
    with args.out.open("x") as f:
        json.dump(report, f, ensure_ascii=False, indent=2, sort_keys=True)
        f.write("\n")
    print(len(report["cases"]), report["programs"])
    require(not report["failed"], report["failed"][:5])


if __name__ == "__main__":
    main()
