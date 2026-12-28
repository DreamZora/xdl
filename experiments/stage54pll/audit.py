"""Cross-check the migrated package against old results and a second, independent schedule."""
from hashlib import sha256
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent


def check(ok, message):
    if not ok:
        raise ValueError(message)


def verify(result):
    previous = json.loads((HERE.parent/"stage9b/results.json").read_bytes())["pll"]
    first, second = result["historical"], result["independent"]
    package = result["lock"]["packages"]["lab.pll"]
    root = HERE.parents[1]
    for f, value in package["files"].items():
        check(sha256((root/"extensions/lab/pll"/f).read_bytes()).hexdigest() == value, f)
    for key in ("pair","sdc","model","events"):
        check(first[key] == previous[key], "9b "+key)
    for key,value in previous["clock_check"].items():
        check(first["clock_check"][key] == value, "9b OpenSTA "+key)
    check(first["clock_check"]["endpoints"] == {
        "original/clk":"clk", "pll/REF":"clk", "pll/FAST":"fast", "sink/clk":"fast"}, "historical pins")
    check(second["clock_check"]["endpoints"] == {
        "original/reference":"reference", "multiply_clock/REF":"reference",
        "multiply_clock/FAST":"fast", "sink/pulse":"fast"}, "independent pins")
    for row,filename in ((first,"project.toml"),(second,"double.toml")):
        check(row["synthesis"] == row["physical"] == row["clock_check"]["path_analysis"] == "not_run",
              "invalid coverage claim")
        for file,digest in (row["files"] | {filename:row["project"]}).items():
            check(sha256((root/"examples/stage54pll"/file).read_bytes()).hexdigest() == digest, file)
    events = second["events"]
    check(second["pair"]["generated"]["multiply"] == 2 and
          second["clock_check"]["report"] == [["main","25.00","0.00","12.50"],
                                               ["derived","12.50","0.00","6.25","(generated)"]], "waveform")
    check(events["LOCK"] == [[62500,1],[112501,0],[287500,1],[412501,0]], "lock times")
    times = [*range(62500,100001,12500),*range(287500,400001,12500)]
    check(events["RISE"] == [[t,1] for t in times] and events["FALL"] == [[t+6250] for t in times],
          "independent edges")
    check(events["SINK"] == [[t+1,int(v)] for t,v in zip(times,"00110011111111")], "independent sink")
    check(result["restored"] and set(result["rejected"]) == set(
        "wrong_pin wrong_sink wrong_report extra_clock device port relation phase owner zero max rate duplicate "
        "stop sink_sample board duty probe_edge missing stale late extra no_unlock".split()), "incomplete controls")
