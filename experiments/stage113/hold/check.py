"""Independent acceptance for the stage-113 diff command."""
from experiments.holdout import submitted
from difflib import SequenceMatcher
from pathlib import Path
from tempfile import TemporaryDirectory
import argparse
import json

from experiments.constant_math.hold.checks import successful
from experiments.stage39c import require
from .evidence import HERE, WIDTHS, exercise, known_cases, prepare


def compare(work, exe, old, new, w, station=False, other=None):
    cmd = [exe, "diff", old + ".xum", new + ".xum", "--json"]
    if station:
        cmd += ["--lib", "station.xum"]
    if other is None:
        cmd += ["-P", f"W={w}"]
    else:
        cmd += ["--old", "-P", f"W={w}", "--new", "-P", f"W={other}"]
    diff = json.loads(successful(work, cmd))
    require(diff["format"] == "xumi-diff-v1", diff)
    return diff


def validate(side, top, bits, latencies):
    m = side["metrics"]
    require(side["top"] == top and m["register_bits"] == bits and not m["ram_bits"], side)
    actual = {pin: path["latency"] for pin, path in side["outputs"].items()}
    require(actual == latencies, (actual, latencies))
    return dict(register_bits=bits, instances=m["instances"], latency=actual)


def station(work, exe, w):
    base = dict(a=1, b=1, c=1, valid=1)
    report = dict(width=w)
    for arm in ("extra", "rewire", "rename"):
        diff = compare(work, exe, "base", arm, w, station=True)
        old = validate(diff["old"], "publish", 3*w+1, base)
        inserted = arm == "extra"
        new = validate(diff["new"], "publish", (3+inserted)*w+1, base | {"b": 1+inserted})
        require(new["instances"] - old["instances"] == int(inserted), new)
        changed = arm != "rename"
        require(diff["changed"] == changed and bool(diff["changes"]) == changed, diff)
        paths = sorted({(c["path"], c["kind"]) for c in diff["changes"]})
        if arm == "rewire":
            require(paths == [("publish.y.reading", "connection")], paths)
            change, = diff["changes"]
            for side, word, file in (("old", "east", "base"), ("new", "west", "rewire")):
                site = change[side]
                require(site["input"].startswith(word + ":") and site["source"] == file + ".xum",
                        site)
                line = (work/site["source"]).read_text().splitlines()[site["line"]-1]
                require(line[site["column"]-1:].startswith(word), "stale input location")
        if inserted:
            require(("publish.repeat_y", "instance") in paths and ("publish.b", "latency") in paths,
                    paths)
            require(any(warning["kind"] == "latency" for warning in diff["warnings"]), diff)
        report[arm] = dict(old=old, new=new, changes=paths)
    width = compare(work, exe, "base", "rename", w, station=True, other=w+1)
    require(width["changed"], width)
    report["resized"] = validate(width["new"], "publish", 3*(w+1)+1, base)
    return report


def edit(work, exe, arm):
    answers = submitted(HERE / "answers") / arm
    submissions = sorted(answers.iterdir())
    require(0 < len(submissions) <= 3, arm)
    draft = (work / "draft.xum").read_text()
    revised = submissions[-1].read_text()
    require(revised.split("        reg original")[0] == draft.split("        reg original")[0], "header changed")
    (work/"answer.xum").write_text(revised)
    changes = [x for x in SequenceMatcher(None, draft.splitlines(), revised.splitlines()).get_opcodes()
               if x[0] != "equal"]
    reports = []
    for w in WIDTHS:
        diff = compare(work, exe, "old", "answer", w)
        old = validate(diff["old"], "badge", 2*w+1, dict(issue=1, grant=1, board=1))
        new = validate(diff["new"], "badge", 3*w+2, dict(issue=2, grant=2, board=1))
        result = exercise(work, exe, "badge", w, "answer", "answer.xum")
        require(all(v["ff"] == 3*w+2 for v in result["costs"].values()), result)
        reports.append(dict(old=old, new=new, **result))
    return dict(attempts=len(submissions), results=reports,
                added=sum(d-c for _, _, _, c, d in changes),
                removed=sum(b-a for _, a, b, _, _ in changes))


def check(exe):
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        prepare(work)
        known = known_cases(work, exe)
        baseline = json.loads((HERE/"baseline.json").read_text())
        require(known == baseline, "candidate changed replay, synthesis, or first errors")
        publications = [station(work, exe, w) for w in WIDTHS]
        drafts = compare(work, exe, "old", "draft", 5)
        require(any(change["path"] == "badge.shade" for change in drafts["changes"]), drafts)
        require(any(warning["kind"] == "latency" for warning in drafts["warnings"]), drafts)
        edits = {arm: edit(work, exe, arm) for arm in ("ir", "diff")}
        return dict(stations=publications, edits=edits)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    args = parser.parse_args()
    print(json.dumps(check(args.compiler.resolve(strict=True)), indent=2, sort_keys=True))
