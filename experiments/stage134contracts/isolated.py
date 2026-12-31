"""Host-side acceptance: run the native checker with only Xumi and test data mounted."""

import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from ..iteration.standalone import RUNTIME
from ..stage47d import __main__ as reference


class Native(reference.Driver):
    def call(self, args, want):
        cmd = ["bwrap", "--die-with-parent", "--unshare-all", "--clearenv"]
        for name in RUNTIME:
            source = Path("/lib/x86_64-linux-gnu") / name
            dest = "/lib64" if name.startswith("ld-") else "/lib/x86_64-linux-gnu"
            cmd.extend(["--ro-bind", source.resolve(strict=True), f"{dest}/{name}"])
        cmd.extend(["--ro-bind", self.compiler, "/xumi", "--bind", self.work, "/project",
                    "--chdir", "/project", "/xumi", "contracts", *args])
        run = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        if run.returncode != reference.CODES[want] or run.stderr:
            raise ValueError((args, run.returncode, run.stdout[:1500], run.stderr[:500]))
        result = json.loads(run.stdout)
        if result["status"] != want:
            raise ValueError((args, result))
        return result


def observations(driver):
    work = driver.work
    for name in ("slot.xum", "slot.jsonl"):
        shutil.copyfile(Path(__file__).with_name(name), work / name)
    design = ["slot.xum", "--sim", "slot.jsonl"]
    pulse = [*design, *reference.FIELD, *reference.ORDER, "--match", "valid_out", "zero",
             "data_out", "--completion", "pulse", "done", "--drain"]
    ok = driver.call([*pulse, "2"], "sampled")
    counts = ok["counts"]
    if (counts["completions"], counts["delivered"], ok["drain"]["peak_wait"]) != (3, 3, 2):
        raise ValueError(ok)
    failure = driver.call([*pulse, "1", "--capture", "drain.json"], "failed")
    again = driver.call([*design, "--replay", "drain.json"], "failed")
    if not again["reproduced"] or again["first"] != failure["first"] or again["simulated"] != 3:
        raise ValueError(again)
    source = work / "slot.xum"
    correct = source.read_text()
    source.write_text(correct.replace("full ? payload : 0", "payload"))
    leak = driver.call([*pulse, "2"], "failed")
    if leak["first"]["rule"] != "match.inactive" or leak["first"]["index"] != 7:
        raise ValueError(leak)
    driver.call([*design, "--observe", "default", "--match", "valid_out", "ignore", "data_out",
                 "--completion", "sticky", "complete", "--drain", "2"], "sampled")
    source.write_text(correct)
    driver.call([*pulse, "2"], "sampled")

    rows = list(map(json.loads, (work / "partial.jsonl").read_text().splitlines()))
    rows[-1]["expect"] = {"data_out": {"known": 30, "value": 22}}
    reference.write(work / "masked.jsonl", rows)
    args = ["UnknownRead.xum", "--events", "masked.jsonl", "--observe", "default"]
    mismatch = driver.call(args, "failed")
    if mismatch["first"]["masks"] != {"lost": 16, "gained": 1, "changed": 8}:
        raise ValueError(mismatch)
    rows[-1]["expect"]["data_out"] = {"known": 15, "value": 15}
    reference.write(work / "masked.jsonl", rows)
    driver.call(args, "sampled")
    print("completion, draining, replay, inactive policy and known-bit observations verified")


def check(compiler):
    with TemporaryDirectory(prefix="xumi native streams ") as temp:
        work = Path(temp)
        driver = Native(work, compiler.resolve(strict=True))
        reference.elastic(driver)
        for depth in (3, 4):
            reference.pipeline(driver, depth)
        reference.crossing(driver)
        for name in ("UnknownRead.xum", "partial.jsonl"):
            shutil.copyfile(reference.HERE / name, work / name)
        driver.check("unknown", ["UnknownRead.xum"], reference.FIELD, ["--events", "partial.jsonl"],
                     "unknown", (6, "after", "unknown", "data_out", "known", None))
        archive = json.loads((reference.HERE / "results.json").read_text())
        if archive["refusals"] != driver.refusals or archive["cases"].keys() != driver.cases.keys():
            raise ValueError("case inventory changed")
        for name, case in driver.cases.items():
            for key, expected in archive["cases"][name].items():
                if key not in ("revision", "prefix_sha256") and expected != case[key]:
                    raise ValueError((name, key, expected, case[key]))
        print(f"{len(driver.cases)} finite traces; {len(driver.refusals)} invalid inputs rejected")
        observations(driver)


if __name__ == "__main__":
    check(Path(sys.argv[1]))
