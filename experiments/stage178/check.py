"""Run the original-frequency divider and short closed loops without a Python runtime in the guest."""
import json
from pathlib import Path
from resource import getrusage, RUSAGE_CHILDREN
from shutil import copyfile
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
from experiments.stage141events.__main__ import require, sandbox


def exercise(work, exe, engine):
    box = sandbox(exe, work)
    for src in (ROOT / "examples/blink/compare/Blink.xum", ROOT / "examples/elastic/next.xum",
                HERE.parent / "stage146/dispatcher.xum", HERE / "blink.toml", HERE / "dispatch.toml",
                HERE / "syntax/elastic.toml", HERE / "syntax/elastic.xumb"):
        copyfile(src, work / src.name)

    def run(dut, plan, code=0, *args):
        option = "--test" if plan.endswith(".xumb") else "--plan"
        cmd = [*box, "bench", dut, option, plan, "--engine", engine, *args]
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
        require(p.returncode == code and not p.stderr,
                (cmd[-8:], code, p.returncode, p.stdout[-500:], p.stderr[:500]))
        out = json.loads(p.stdout)
        if code == 2:
            require(out["status"] == "error" and "E_BENCH" in out["error"], out)
        else:
            require(out["format"] == "xumi-bench-v2" and out["engine"] == engine, out)
            want = "failed" if code == 1 or "--replay" in args else "sampled"
            require(out["status"] == want, out)
        return out

    # CLK_HZ=49,999,996 yields HALF=12,499,999, one edge too early.
    bad = run("Blink.xum", "blink.toml", 1, "-P", "CLK_HZ=49999996")
    require(bad["first"] == dict(kind="expect", phase=2, pin="after.led", actual=1,
                                 expected=0, tick=24_999_999, step=25_000_000,
                                 source_step=25_000_000), bad)
    start = monotonic()
    blink = run("Blink.xum", "blink.toml")
    elapsed = monotonic() - start
    require(blink["steps"] == 100_000_020 and blink["first"] is None, blink)
    require("trace" not in blink and "trace" not in bad, "unexpected full trace")
    require(blink["checks"] == [1, 12_499_999, 12_500_000, 1, 0, 1, 12_499_999, 1], blink)
    result = dict(stage=178, case="blink", engine=engine, ticks=blink["steps"],
                  checks=blink["checks"], first_early=bad["first"], seconds=elapsed,
                  max_child_rss_kib_so_far=getrusage(RUSAGE_CHILDREN).ru_maxrss)
    print(json.dumps(result), flush=True)

    script = (work / "elastic.xumb").read_text()
    (work / "bad.xumb").write_text(script.replace("drive ready_out = prev.valid_out",
                                                 "drive ready_out = prev.valid_out drive ready_out = 1"))
    require("duplicate ready_out" in run("next.xum", "bad.xumb", 2)["error"], "drive conflict")
    elastic = run("next.xum", "elastic.xumb")
    require(elastic == run("next.xum", "elastic.toml"), "different plan and script results")
    require(elastic["scores"]["payload"] == dict(accepted=1, delivered=1, pending=0, cancelled=0)
            and [b["hits"] for b in elastic["crosses"]["flow"]] == [1, 1, 1], elastic)
    require(elastic["trace"][7]["before"]["data_out"] == 42
            and elastic["trace"][7]["after"]["valid_out"] == 0, "lost final transfer")

    # Exercise exactly the test bodies a skill reader copies, not a
    # parallel fixture. Both spellings must lower to the same inputs.
    skill = ROOT / ".agents/skills/xumi"
    text = (skill / "references/bench.md").read_text()
    for fmt in ("xumb", "toml"):
        body = text.split(f"```{fmt}\n", 1)[1].split("\n```", 1)[0]
        (work / f"clear.{fmt}").write_text(body)
    copyfile(skill / "assets/pair/fault/counter.xum", work / "counter.xum")
    counter = run("counter.xum", "clear.xumb", 1, "--shrink")
    require(counter["first"] == dict(kind="expect", tick=5, step=6, phase=3,
                                      expected=0, actual=1, source_step=6, pin="after.q"), counter)
    (work / "counter.json").write_text(json.dumps(counter))
    run("counter.xum", "clear.toml", 0, "--replay", "counter.json")
    copyfile(skill / "assets/pair/counter.xum", work / "counter.xum")
    fixed = run("counter.xum", "clear.xumb")
    require(fixed["checks"] == [1, 1, 1] and fixed == run("counter.xum", "clear.toml"), fixed)

    plan = (work / "dispatch.toml").read_text()
    (work / "fifo.toml").write_text(plan.replace('"id"', '"fifo"'))
    fault = run("dispatcher.xum", "fifo.toml", 1, "--shrink")
    require(fault["first"] == dict(kind="mismatch", score="work", source_step=16,
                                    step=16, tick=15, phase=5, accepted_at=12,
                                    expected=[17], actual=[34]), fault)
    small = fault["reduced"]
    require(small["steps"] < 16 and small["trace"][-1]["inputs"]["ticket"] == 34, small)
    for field in ("kind", "score", "source_step", "accepted_at", "expected", "actual"):
        require(fault["first"][field] == small["first"][field], small)
    saved = work / "fault.json"
    saved.write_text(json.dumps(fault))
    replay = ["--replay", saved.name]
    require(run("dispatcher.xum", "fifo.toml", 0, *replay)["reproduced"], "wrong replay")
    small["trace"][-1]["inputs"]["ticket"] = 17
    saved.write_text(json.dumps(fault))
    run("dispatcher.xum", "fifo.toml", 2, *replay)
    good = run("dispatcher.xum", "dispatch.toml")
    require(good["steps"] == 24 and good["scores"]["work"]
            == dict(accepted=3, delivered=2, pending=0, cancelled=1), good)
    require([row["tick"] for row in good["trace"]
             if row["inputs"]["clk"] and row["before"]["retired"]] == [15, 19], good)
    print(json.dumps(dict(stage=178, case="feedback", engine=engine, status="passed",
                          skill_error=counter["first"], skill_checks=fixed["checks"],
                          elastic=elastic["scores"], dispatch=good["scores"],
                          first=fault["first"], reduced_steps=small["steps"])))


if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        exercise(Path(tmp), Path(sys.argv[1]).resolve(strict=True), sys.argv[2])
