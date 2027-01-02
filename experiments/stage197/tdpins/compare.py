"""Compare real swapped routes and native local projections. All vendor inputs stay offline."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path
import subprocess

from ...evidence_output import save_report
from ...stage133bind.sandbox import libs
from ..td.__main__ import BOX
from ..tddata.compare import REVISION


def run(command, log):
    proc = subprocess.run([*BOX, *command], stdin=subprocess.DEVNULL,
                          env={"PATH": "/usr/bin:/bin"}, capture_output=True,
                          text=True, timeout=180)
    save_report(log, proc.stderr)
    return proc


def main():
    cli = ArgumentParser(description=__doc__)
    for field in ("kit", "first", "second", "new", "graph", "package", "planes", "out"):
        cli.add_argument("--"+field, type=Path, required=True)
    args = cli.parse_args()
    if (args.kit / "revision.txt").read_text().strip() != REVISION:
        cli.error("expected Actions kit " + REVISION)
    os.umask(0o077)
    out = args.out.resolve()
    out.mkdir()
    native = out / "native"
    native.mkdir()
    model = out / "model"
    model.mkdir()
    src = Path(__file__).resolve().parent.parent
    reader = ["--ro-bind", "/usr", "/usr", "--symlink", "usr/bin", "/bin",
              "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
              "--ro-bind", src / "tdpins/readback.py", "/pins.py",
              "--ro-bind", src / "tddata/check.py", "/check.py",
              "--ro-bind", src / "tddata/compare.py", "/projection.py",
              "--ro-bind", src / "tdtruth/readback.py", "/readback.py",
              "--ro-bind", src / "tdtruth/readback.py", "/controls.py",
              "--ro-bind", src / "tdgraph/readback.py", "/graph.py",
              "--ro-bind", src / "td/frames.py", "/frames.py",
              "--ro-bind", args.package.resolve() / "td.log", "/package/td.log",
              "--ro-bind", args.graph.resolve(), "/full.dmp", "--chdir", "/tmp"]
    for name in ("first", *(f"plane{i}" for i in range(5))):
        reader.extend(["--ro-bind", (args.planes/name).resolve(), "/planes/"+name])
    for name in ("first", "ab", "cd", "both"):
        source = args.second if name == "both" else args.first
        reader.extend(["--ro-bind", (source/name).resolve(), "/controls/"+name])
    python = ["/usr/bin/python3", "-SB", "/pins.py"]
    prepare = run([*reader, "--ro-bind", src / "tddata/window.toml", "/window.toml",
                   "--bind", model, "/model", *python, "calibrate"], out / "calibrate.log")
    if prepare.returncode:
        raise ValueError("calibration failed")
    save_report(out / "calibration.json", prepare.stdout)

    exe = (args.kit / "xumi").resolve(strict=True)
    producer = ["--ro-bind", exe, "/xumi", *libs([exe]),
                "--ro-bind", src / "tddata/truth_probe.xum", "/probe.xum"]
    for case in json.loads(prepare.stdout)["runs"]:
        name = case["name"]
        work = native / name
        work.mkdir()
        save_report(work / "pins.json", json.dumps(case["pins"])+"\n")
        proc = run([*producer, "--ro-bind", model / case["package"], "/data",
                    "--bind", work, "/work", "--chdir", "/work", "/xumi",
                    "implement", "/probe.xum", "-P", f"T={case['table']}", "--device-data", "/data",
                    "--pins", "pins.json", "--seed", "1", "--out", "delivery"], work / "stderr.log")
        if case["reject"]:
            if proc.returncode != 1 or (work / "delivery").exists() or "congestion" not in proc.stderr:
                raise ValueError(f"{name}: expected routing rejection")
        elif proc.returncode or json.loads(proc.stdout)["implementation"] != "native":
            raise ValueError(f"{name}: native delivery failed")
    available = [*reader, "--ro-bind", native, "/native",
                 "--ro-bind", args.second.resolve(), "/second",
                 "--ro-bind", args.new.resolve(), "/new"]
    audit = run([*available, *python, "audit"], out / "audit.log")
    if audit.returncode:
        raise ValueError("audit failed")
    save_report(out / "report.json", audit.stdout)


if __name__ == "__main__":
    main()
