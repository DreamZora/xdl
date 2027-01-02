"""Run the same Xumi control pair against eight local, calibrated observation windows."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path

from ...evidence_output import save_report
from ...stage133bind.sandbox import libs
from ..td.reports import require
from ..tdpins.compare import run
from .events import design
from .fixtures import TEST
from .generate_check import TARGETS


REVISION = "62cb52613fc84d1c982c0ba747d90a870b5a98f597ff70dfa7a21a2a6c551c56"
HERE = Path(__file__).resolve().parent
SPLIT = """module clock_pair(in clk: clock, in rst: reset, in en: bit @ctr,
                  in data: uint[2] @ctr, out q: uint[2] @ctr) {
    domain ctr = rising(clk) reset sync high(rst)
    sync ctr {
        reg lane_a: bit = 0
        reg lane_b: bit = 0
        next lane_a = en ? bit_at(data,0) : lane_a
        next lane_b = en ? bit_at(data,1) : lane_b
        drive q = cat(lane_b, lane_a)
    }
}
"""


def produce(exe, out):
    model = out / "model"
    native = out / "native"
    faults = out / "faults"
    producer = ["--ro-bind", exe, "/xumi", *libs([exe]),
                "--ro-bind", model/"pins.json", "/pins.json"]
    rejected = {}

    def deliver(target, package, text, negative=None):
        target.mkdir(parents=True)
        save_report(target/"clock_pair.xum", text)
        proc = run([*producer, "--ro-bind", model/package/"device.toml", "/device/device.toml",
                    "--bind", target, "/work", "--chdir", "/work",
                    "/xumi", "implement", "clock_pair.xum", "--device-data", "/device",
                    "--pins", "/pins.json", "--seed", "1", "--out", "delivery"], target/"stderr.log")
        if negative:
            require(proc.returncode == 1 and all(phrase in proc.stderr for phrase in negative)
                    and not (target/"delivery").exists(), "unexpected rejection: "+target.name)
            rejected[target.name] = negative[0]
        else:
            require(proc.returncode == 0, "native production failed in "+str(target))
            report = json.loads(proc.stdout)
            require(report["implementation"] == "native" and report["status"] == "ok", "implementation")

    site = TARGETS[0]
    # First show that splitting the state alone does not force the rejection.
    deliver(faults/"split", site, SPLIT)
    deliver(faults/"opposed", site, SPLIT.replace("lane_b = en ?", "lane_b = !en ?"),
            ("E_IMPLEMENT", "no available", "resources and settings"))
    deliver(faults/"absent", "absent", design(0),
            ("E_IMPLEMENT", "no available", "resources and settings"))
    deliver(faults/"priority", "priority", design(0), ("E_DEVICE_DATA", "priority"))
    deliver(faults/"foreign", site, SPLIT.replace("data,1) : lane_b", "data,1) : lane_a"),
            ("E_IMPLEMENT", "no matching table"))
    deliver(faults/"opposite", "opposite", design(0))
    deliver(faults/"crossed", "crossed", design(41))
    for position in TARGETS:
        for mask in TEST:
            deliver(native/position/str(mask), position, design(mask % 64))
    require((faults/"split/delivery/image.bit").read_bytes() ==
            (native/site/"0/delivery/image.bit").read_bytes(), "word/split difference")
    return rejected


def main():
    parser = ArgumentParser(description=__doc__)
    for key in ("out", "kit", "prediction", "test"):
        parser.add_argument("--"+key, required=True, type=Path)
    args = parser.parse_args()
    if (args.kit/"revision.txt").read_text().strip() != REVISION:
        parser.error("expected Actions build " + REVISION)
    os.umask(0o077)
    out = args.out.resolve()
    out.mkdir()
    model = out/"model"
    model.mkdir()
    reader = ["--ro-bind", "/usr", "/usr", "--symlink", "usr/bin", "/bin",
              "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
              "--ro-bind", HERE/"generate_check.py", "/generate_check.py",
              "--ro-bind", HERE/"fixtures.py", "/fixtures.py",
              "--ro-bind", HERE.parent/"td/frames.py", "/frames.py",
              "--ro-bind", args.prediction.resolve(strict=True), "/prediction.json",
              "--chdir", "/tmp"]
    python = ["/usr/bin/python3", "-SB", "/generate_check.py"]
    start = run([*reader, "--ro-bind", HERE.parent/"tddata/window.toml", "/window.toml",
                 "--bind", model, "/model", *python, "prepare"], out/"prepare.log")
    require(start.returncode == 0, "device declarations")
    rejected = produce((args.kit/"xumi").resolve(strict=True), out)
    # The TD work products become visible to the auditor only after all
    # independent native deliveries and corrupt-declaration controls exist.
    for key, source in dict(check="check", predict="predict", projection="compare", sites="sites",
                            reader="../tdclock/reader", readback="../tdtruth/readback").items():
        reader.extend(["--ro-bind", (HERE.parent/"tddata"/(source+".py")).resolve(), "/"+key+".py"])
    # The reader imports the table predictor, but only uses its PNL/SDF checks.
    from ..tddata.__main__ import LABELS
    save_report(out/"tables.json", json.dumps(LABELS)+"\n")
    result = run([*reader, "--ro-bind", out/"tables.json", "/tables.json",
                  "--ro-bind", args.test.resolve(strict=True), "/controls",
                  "--ro-bind", out/"native", "/native", "--ro-bind", out/"faults", "/faults",
                  *python, "audit"], out/"audit.log")
    require(result.returncode == 0, "physical comparison")
    report = json.loads(result.stdout)
    report.update(revision=REVISION, rejected=rejected, split_equivalent=True)
    save_report(out/"report.json", json.dumps(report, indent=2)+"\n")


if __name__ == "__main__":
    main()
