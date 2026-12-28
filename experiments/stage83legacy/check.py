"""Recompute the old library receipt, 14-way screen, reruns and edit histories."""
import argparse
from pathlib import Path
import shutil

from ..stage72 import encode, require
from ..stage74 import digest, focus, report, support
from ..stage74edits.report import summarize as edits
from ..stage75.receipt import validate as library
from . import RC1, ROOT, read
from .manifest import verify

FILES = ("previous.json", "library.json", "identity.json", "runs/runs.json.gz", "runs/support.json.gz",
         "runs/focus.json.gz", "paired/samples.json.gz", "repeat/samples.json.gz")


def history(packs, receipt):
    reference = read(RC1)
    require(packs == dict(preview=reference["baseline"], rc1=reference["package"]), "old installations")
    library(receipt)
    require(receipt == read(ROOT/"stage75/rc.json") and receipt["report"] == reference["reports"]["stdlib"],
            "changed RC1 library")


def observations(raw, reference):
    for name in report.names():
        # Source paths in first-error text and maps include the freshly
        # allocated directory. The runner compares full bytes inside the pair.
        current, old = raw["cases"][name], reference["cases"][name]
        require(current["input"] == old["input"]
                and current["fault"]["mark"] == old["fault"]["mark"], f"changed {name}")


def map_controls(cases):
    canonical = cases["canonical"]
    old = read(ROOT/"stage74/rc/support.json.gz")["maps"]["cases"]
    # Both stale diagnoses include the absolute temp directory. All other
    # outcomes are path independent with the default /tmp layout.
    for key in old.keys() - {"stale", "options"}:
        require(cases[key]["outcome"] == old[key]["outcome"], f"changed {key} response")
    for key in ("wrong_file", "sim", "options"):
        require(all(canonical[k] == cases[key][k] for k in ("sha256", "size")), "changed canonical bytes")
    for key, delta in (("whitespace", 1), ("stale", 1), ("truncated", -6)):
        require(cases[key]["size"] == canonical["size"] + delta and
                cases[key]["sha256"] != canonical["sha256"], f"wrong {key} mutation")
    require(cases["whitespace"]["outcome"] == canonical["outcome"]
            and cases["stale"]["outcome"] == cases["options"]["outcome"]
            and cases["duplicate"]["size"] > canonical["size"]
            and cases["depth"]["size"] > cases["duplicate"]["size"], "map controls")


def reruns(raw, table, again):
    require(again["tools"] == raw["tools"] and again["cpu"] == 10, "repeat programs or CPU")
    review = focus.summarize(table, again["runs"])
    require(review == again["summary"], "stale follow-up")
    return [f"{name}.{key}" for name, groups in review.items() for key, col in groups.items()
            if col["delta_pct"] > col["noise_pct"]]


def edit_report(data, old, new, replies):
    result = edits(data)
    require(result["complete"] and result["host"]["cpu"] == 10 and result["edits"] == 1010
            and result["compilers"] == dict(reference=old, candidate=new)
            and data["replies"] == replies, "incomplete edits, wrong compilers or changed replies")
    return [key for key, col in result["cases"].items() if col["response_ns"]["review"]]


def audit(root, candidate):
    history(read(root/"previous.json"), read(root/"library.json"))
    identity = read(root/"identity.json")
    tools = verify(identity, candidate)
    raw = read(root/"runs/runs.json.gz")
    require(raw["tools"] == tools and raw["rounds"] == 7 and raw["cpus"] == [9, 10, 11, 12],
            "unexpected stage 74 programs or schedule")
    table = report.validate(raw)
    observations(raw, read(ROOT/"stage74/rc/runs.json.gz"))
    extra = read(root/"runs/support.json.gz")
    support.match(tools, extra["reports"], extra["maps"])
    map_controls(extra["maps"]["cases"])
    risks = reruns(raw, table, read(root/"runs/focus.json.gz"))
    old = tools["base"]["compiler"]
    replies = read(ROOT/"stage74edits/rc/samples.json.gz")["replies"]
    tails = {key: edit_report(read(root/key/"samples.json.gz"), old, compiler, replies)
             for key, compiler in (("paired", candidate["compiler"]), ("repeat", old))}
    retry = root/"retry.json"
    if retry.exists():
        result = read(retry)
        require(result["first"] == "RuntimeError: Products_A65_B65/group: Command '('vvp', 'sim')' "
                "timed out after 150 seconds" and report.sha(result["log"])
                and set(result["cases"]) == set(read(ROOT/"stage46h/results.json")["cases"])
                and len(result["cases"]) == 42 and result["jobs"] == 4, "incomplete 46h retry")
    return dict(package=candidate, reports={k: digest(root/k) for k in FILES},
                retry=digest(retry) if retry.exists() else None,
                selected=focus.select(table), repeated=risks, tails=tails)


def save(root, archive, candidate):
    folder = root/"stdlib"
    if (root/"retry").exists():
        first = folder/"stage46h.log"
        folder = root/"retry"
        cases = [s.split()[0] for s in (folder/"stage46h.log").read_text().splitlines()]
        record = dict(first=first.read_text().splitlines()[-1], log=digest(first), cases=cases, jobs=4)
        (root/"retry.json").write_bytes(encode(record))
    require(read(root/"identity.json") == read(root/"before.json") == read(root/"end.json")
            and read(root/"previous.json") == read(root/"after.json")
            and read(root/"library.json")["report"] == digest(folder/"results.json"), "input drift")
    expected = audit(root, candidate)
    archive.mkdir()
    for name in FILES:
        (archive/name).parent.mkdir(exist_ok=True)
        shutil.copyfile(root/name, archive/name)
    if expected["retry"]:
        shutil.copyfile(root/"retry.json", archive/"retry.json")
    (archive/"summary.json").write_bytes(encode(expected))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    parser.add_argument("package", type=Path)
    parser.add_argument("--archive", type=Path)
    args = parser.parse_args()
    meta = read(args.package)
    if args.archive:
        save(args.work, args.archive, meta)
    path = args.archive or args.work
    result = audit(path, meta)
    require(result == read(path/"summary.json"), "stale summary")
    print(encode(result).decode(), end="")
