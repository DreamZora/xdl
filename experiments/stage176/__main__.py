"""Check shared edits, replay scopes, wrong drafts and recovery in isolation."""
import argparse
import json
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory

from experiments.stage78lang import require
from experiments.stage133bind.sandbox import isolate
from . import invoke


SOURCE = Path(__file__).resolve().parents[1] / "stage162"
FILES = ("panel.xum", "capture.xum", "monitor.xum", "xumi.toml")
QUERY = ["assist", "xumi.toml", "--context", "--review", "review.json", "--path", "panel.other.saved"]


def check_example(cmd, work, engine, example):
    require(example["topic"] == "sync", example)
    source = invoke(cmd, "explain", "sync").stdout
    require(example["source"] == source, "example version mismatch")
    (work / "sample.xum").write_text(source)
    # Clear an already-set register while stalled, not just the built-in samples.
    samples = [dict(inputs=dict(rst=r, en=e, d=d), expect={"q": q}) for r, e, d, q in
               [(1, 0, 0, 0), (0, 1, 1, 1), (1, 0, 1, 0), (0, 0, 1, 0)]]
    (work / "sample.jsonl").write_text("".join(json.dumps(row) + "\n" for row in samples))
    trace = invoke(cmd, "sample.xum", "--sim", "sample.jsonl", "--engine", engine)
    end = json.loads(trace.stdout.splitlines()[-1])
    require(end["engine"] == engine and end["checked"] == len(samples), end)


def check_preview(cmd, work, engine, mode, overlays):
    request = dict(version=1, top="/work/panel.xum", libs=["/work/capture.xum", "/work/monitor.xum"],
                   engine=engine, sim=mode + ".jsonl", overlays=overlays,
                   emit=["sv", "v", "rtlil", "gates"])
    run = invoke(cmd, "--session-v1", stdin=json.dumps(request) + "\n")
    reply = json.loads(run.stdout)
    end = reply["trace"][-1]
    require(end["engine"] == engine and end["checked"] == 4, end)
    require(sorted(reply["artifacts"]) == sorted(request["emit"]), reply.keys())
    for actual, expected in zip(reply["trace"][:-1], (work / request["sim"]).read_text().splitlines(), strict=True):
        require(actual["after"] == json.loads(expected)["expect"], actual)


def run_case(cmd, work, engine, mode):
    shared = mode == "shared"
    (work / (mode + ".jsonl")).write_bytes((SOURCE / (mode + ".jsonl")).read_bytes())
    plan = dict(tests=[dict(name="lanes", sim=mode + ".jsonl")], limits={"register_bits": 2})
    if mode == "start":
        plan["intent"] = {"kind": "refactor"}
        overlays = {"/work/panel.xum": (work / "panel.xum").read_text().replace(
            "drive any = watch.live", "let alarm = watch.live\n        drive any = alarm")}
    else:
        plan["intent"] = dict(kind="feature", witness="lanes",
                              triggers={"lanes": {"inputs": {"a": 1, "b": 1}, "domain": "default"}})
        edit = ["editor", "edit", "--project", "xumi.toml"]
        edits = json.loads((SOURCE / (mode + ".json")).read_text())
        if shared:
            plan["wiring"] = "wiring.json"
            (work / "wiring.json").write_text(json.dumps(edits["wiring"]))
        edits["baseline"] = json.loads(invoke(cmd, *edit).stdout)["snapshot"]
        (work / "edit.json").write_text(json.dumps(edits))
        overlays = json.loads(invoke(cmd, *edit, "edit.json").stdout)["overlays"]
    require(set(overlays) == ({"/work/panel.xum", "/work/capture.xum"} if shared else {"/work/panel.xum"}),
            overlays.keys())
    (work / "review.json").write_text(json.dumps(plan))
    base = invoke(cmd, *QUERY, "--limit", "1")
    (work / "base.json").write_text(base.stdout)
    result = json.loads(base.stdout)
    brief = result["context"]
    require(brief["view"] == "baseline" and brief["truncated"], brief["view"])
    require(brief["criteria"]["intent"]["kind"] == plan["intent"]["kind"], brief["criteria"])
    require(brief["impact"]["shared_signals"] == ["panel.first.saved", "panel.other.saved"], brief["impact"])
    first = result["review"]["context"]["first"]
    if mode == "start":
        require(first is None, first)
        check_example(cmd, work, engine, brief["example"])
    else:
        require(first["index"] == 2 and first["signal"] == ("left" if shared else "right"), first)
    query = [*QUERY, "--baseline", "base.json"]
    expanded = json.loads(invoke(cmd, *query, "--limit", "64").stdout)["context"]
    require(expanded["impact"] == brief["impact"] and not expanded["truncated"], expanded["impact"])
    require(len(expanded["signals"]) > len(brief["signals"]), "missing extra context")
    panel = overlays["/work/panel.xum"]
    (work / "bad.xum").write_text(panel.replace("drive right = other.q", "drive right = ghost"))
    invalid = json.loads(invoke(cmd, *query, "--replace", mode + ".jsonl=bad.xum", code=2).stdout)
    require(invalid["diagnostic"]["code"] == "E_ASSIST" and "context" not in invalid, invalid)
    replacements = []
    for name, source in overlays.items():
        draft = Path(name).stem + ".draft"
        (work / draft).write_text(source)
        replacements.extend(["--replace", f"{name}={draft}"])
    draft = [*query, *replacements, "--full"]
    if shared:
        before, sep, calls = panel.partition("sync rising")
        swapped = calls.replace("clear_a", "temp").replace("clear_b", "clear_a").replace("temp", "clear_b")
        (work / "panel.draft").write_text(before + sep + swapped)
        wrong = json.loads(invoke(cmd, *draft, code=1).stdout)
        require(wrong["review"]["wiring"]["diagnostic"]["code"] == "E_WIRING", wrong["review"]["wiring"])
        require(wrong["context"]["view"] == "draft", wrong["context"]["view"])
        (work / "panel.draft").write_text(panel)
    valid = json.loads(invoke(cmd, *draft).stdout)
    review = valid["review"]
    context = valid["context"]
    require(context["view"] == "draft" and review["tests"]["lanes"]["checked"] == 4, review["tests"])
    require(review["selection"] == dict(scope="full", selected=["lanes"], deferred=[]), review["selection"])
    modes = {row["path"]: row["parameters"]["MODE"] for row in context["instances"] if row["module"] == "capture"}
    require(modes == {"panel.first": 1, "panel.other": 2 if mode == "local" else 1}, modes)
    if mode == "start":
        require(review["intent"]["evidence"]["lanes"]["matched_samples"], review["intent"])
    if shared:
        require(review["wiring"]["checked"] == 2, review["wiring"])
    check_preview(cmd, work, engine, mode, overlays)
    (work / "panel.draft").write_bytes((work / "bad.xum").read_bytes())
    invalid = json.loads(invoke(cmd, *draft, code=2).stdout)
    require(invalid["diagnostic"]["code"] == "E_NAME" and "context" not in invalid, invalid)
    restored = json.loads(invoke(cmd, *query, "--limit", "1").stdout)
    require(restored == result, "baseline changed after draft")
    for name in FILES:
        require((work / name).read_bytes() == (SOURCE / name).read_bytes(), name)
    return dict(engine=engine, edit=mode, files=sorted(overlays), outside_rejected=True,
                source_bytes=[brief["source_bytes"], expanded["source_bytes"]],
                signal_rows=[len(brief["signals"]), len(expanded["signals"])],
                supplement_requests=1, rerun=review["selection"], checked=4, recovered=True)


def check_skill(cmd, work, engine):
    examples = SOURCE.parents[1] / ".agents/skills/xumi/assets/pair"
    for name in ("counter_pair.xum", "wiring.json", "review.json", "smoke.jsonl", "test.jsonl"):
        copyfile(examples / name, work / name)
    copyfile(examples / "fault/counter.xum", work / "counter.xum")
    copyfile(examples / "counter.xum", work / "fixed.xum")
    query = ["assist", "counter_pair.xum", "--lib", "counter.xum", "--context",
             "--review", "review.json", "--path", "counter_pair.left.count"]
    result = invoke(cmd, *query)
    (work / "fault.json").write_text(result.stdout)
    base = json.loads(result.stdout)
    impact = base["context"]["impact"]
    require(impact["instance_outputs"] == ["counter_pair.a"] and
            impact["shared_outputs"] == ["counter_pair.a", "counter_pair.b"], impact)
    first = base["review"]["context"]["first"]
    require((first["test"], first["index"], first["signal"], first["expected"], first["actual"])
            == ("paused", 4, "a", 0, 1), first)
    draft = [*query, "--baseline", "fault.json", "--replace", "counter.xum=fixed.xum"]
    review = json.loads(invoke(cmd, *draft, "--full").stdout)["review"]
    require(review["wiring"]["checked"] == 4 and not review["budget"]["violations"], review["wiring"])
    require(review["selection"]["selected"] == ["basic", "paused"], review["selection"])
    require(review["intent"]["evidence"]["paused"]["first_trigger"]["index"] == 4, review["intent"])
    return dict(engine=engine, edit="skill-fix", witness=first, rerun=review["selection"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--jit", type=Path)
    args = parser.parse_args()
    reports = []
    for exe, engine in [(args.compiler, "interpreter"), (args.jit, "orc")]:
        if exe is None:
            continue
        with TemporaryDirectory() as directory:
            work = Path(directory)
            cmd = [*isolate(exe, work), "/xumi"]
            for name in FILES:
                copyfile(SOURCE / name, work / name)
            for mode in ("local", "shared", "start"):
                reports.append(run_case(cmd, work, engine, mode))
            reports.append(check_skill(cmd, work, engine))
    print(json.dumps(reports, indent=2))


if __name__ == "__main__":
    main()
