"""Replay both windows, their fixed inputs and independent peak measurements."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..stage74 import digest
from ..stage74.report import require
from ..stage79a import ORDERS, PHASES
from ..stage79events import edits
from ..stage79events.report import paired
from ..stage82cpu.report import collect
from ..stage82delivery import read
from ..stage82events.inputs import prepare
from ..stage82events.report import validate
from . import historical
from .manifest import verify


def edge(observed, expected):
    ref = historical("stage79c/edge/results.json.gz")
    ref["programs"] = expected["binaries"]
    require(observed == ref and not observed["failed"] and len(observed["cases"]) == 86,
            "different map diagnostics")


def bad_inputs(observed):
    prior = historical("stage79c/samples.json.gz")
    require(observed.keys() == PHASES.keys(), "missing duplicate workload")
    for name, data in observed.items():
        require(data["input"] == prior["runs"][name]["duplicate"]["input"]
                and data["error"] == prior["cases"][name]["controls"]["duplicate key"], "duplicate error")


def memory(values):
    require(set(values) == set("ABR") and all(type(v) is int and v > 0 for v in values.values()), "peak")
    return dict(peak_kib=values, review=values["B"] > 1.10*max(values["A"], values["R"]))


def check_session(sample, frozen):
    require(sum(sample[k+"_ns"] for k in ("send", "initial", "receive")) == sample["wall_ns"]
            and sample["checked_ns"] == sample["wall_ns"]+sample["validate_ns"], "invalid session boundaries")
    require((sample["checksum"], sample["reply"]) == (frozen["checksum"], frozen["reply"])
            and sample["request"] > 0, "unexpected R8 reply")


def window(row, cases, baseline):
    entries = row["extra"]
    require(row["kernel_inputs"] == cases and entries["kernel"].keys() == row["kernel_errors"].keys()
            == cases.keys(), "incomplete kernel inputs")
    require(row["r8"] == baseline["identity"] and row["first"]["A"] == row["first"]["B"]
            and row["first"]["A"]["mark"] == baseline["fault"]["mark"], "incorrect R8 first error")
    editor = entries["editor"]
    edits.verify(editor, row["cpu"])
    require(editor["replies"] == baseline["edits"]["replies"], "unexpected editor reply")
    bad_inputs(entries["duplicate"])
    stats = {}
    duration = sum(s["wall"] for group in row["runs"].values() for r in group
                   for stages in r["values"].values() for s in stages.values())

    def compare(name, data, wall, cpu, wait, rss=None):
        nonlocal duration
        series = {}
        for field in (wall, cpu):
            series[field] = paired([{k: v[field] for k, v in values.items()} for values in data], True)
        elapsed = {k: sum(values[k][wall] for values in data) for k in "ABR"}
        series["wait_fraction"] = {k: sum(r[k][wait] for r in data)/elapsed[k] for k in "ABR"}
        duration += sum(elapsed.values())
        if rss:
            series["memory"] = memory({k: max(r[k][rss] for r in data) for k in "ABR"})
        stats[name] = series

    def check_runs(runs):
        require([r["order"] for r in runs] == ORDERS, "incorrect order")
        for run in runs:
            require(set(run["values"]) == set("ABR"), "missing identity")
            for sample in run["values"].values():
                require(sample["cpu"] == row["cpu"] and sample["private_core"] is True
                        and sample["affinity"] == [row["cpu"]] and sample["cpu_ns"] > 0, "wrong placement")
        return [r["values"] for r in runs]

    for name, case in cases.items():
        runs = check_runs(entries["kernel"][name])
        require(row["kernel_errors"][name] == dict(A=case["fault"], B=case["fault"]), "kernel first error")
        for values in runs:
            for sample in values.values():
                validate(sample, case, row["cpu"])
        key = "kernel."+name
        compare(key, runs, "wall", "cpu_ns", "wait", "rss")
        for phase in ("build", "plan", "kernel", "thread"):
            stats[key][phase] = paired([{k: v[phase] for k, v in r.items()} for r in runs], True)
    for name, info in entries["duplicate"].items():
        runs = check_runs(info["values"])
        require(all(0 <= v["wait"] <= v["wall"] for r in runs for v in r.values()), "duplicate accounting")
        compare("duplicate."+name, runs, "wall", "cpu_ns", "wait")
    sessions = check_runs(entries["session"])
    frozen = baseline["events"][0]["values"]["B"]["session"]
    require(len({v["request"] for r in sessions for v in r.values()}) == 1, "different R8 request")
    for r in sessions:
        for sample in r.values():
            check_session(sample, frozen)
            require(sample["wait_ns"] >= 0 and sample["rss"] > 0, "invalid session measurement")
    compare("session", sessions, "wall_ns", "cpu_ns", "wait_ns", "rss")
    steps = {}
    for edit in editor["rows"]:
        if edit["round"]:
            key = f'edit.{edit["step"]}.{edit["mode"]}'
            steps.setdefault(key, {}).setdefault(edit["round"], {})[edit["label"]] = edit
    require(len(steps) == 21, "missing editor path")
    for name, rounds in steps.items():
        compare(name, list(rounds.values()), "checked_ns", "cpu_ns", "wait_ns", "peak")
    require(duration <= row["samples"][-1]["seconds"]*1e9, "truncated combined monitoring")
    return stats


def judge(series, peak_review=False):
    if peak_review:
        return "peak-risk"
    if any(all(v["tail"] if "tail" in v else all(v["tail_review"].values()) for v in windows)
           for windows in series):
        return "tail-risk"
    if any(all(v["direction"] == "slower" for v in windows) for windows in series):
        return "slower"
    if all(v["direction"] == "faster" for windows in series for v in windows):
        return "faster"
    return "uncertain"


def audit(directory, revision):
    root = directory/"shared"
    manifest = read(root/"manifest.json.gz")
    expected = verify(manifest, revision)
    edge(read(root/"edge.json.gz"), expected)
    delivery = collect(root, expected=expected)
    stamp = digest(root/"manifest.json.gz")
    raw = [read(root/f"{i}.json.gz") for i in (1, 2)]
    rss = read(root/"rss.json")
    require(all(w["manifest"] == stamp for w in [*raw, rss]), "different manifest")
    require(raw[0]["first"] == raw[1]["first"] and raw[0]["preflight"] != raw[1]["preflight"],
            "window mismatch")
    baseline = historical("stage79d/events/1.json.gz")
    with TemporaryDirectory() as tmp:
        cases = prepare(Path(tmp))
    extra = [window(w, cases, baseline) for w in raw]
    bad_inputs(rss["duplicate"])
    peaks = {"duplicate."+name: memory(v["values"]) for name, v in rss["duplicate"].items()}
    peaks["session"] = memory({k: v["peak"] for k, v in rss["session"].items()})
    require(all(x["checksum"] == baseline["events"][0]["values"]["A"]["session"]["checksum"]
                for x in rss["session"].values()), "unexpected RSS reply")
    quiet = delivery["quiet"] and all(max(stat["wait_fraction"].values()) < .01
                                      for w in extra for stat in w.values())
    verdict = {}
    for name in PHASES:
        columns = [[w["results"][name][k] for w in delivery["windows"]] for k in ("wall", "cpu_ns")]
        verdict["delivery."+name] = judge(columns, delivery["memory"][name]["review"])
    for name in extra[0]:
        fields = {"edit": ("checked_ns",), "kernel": ("kernel", "thread"), "session": ("wall_ns", "cpu_ns"),
                  "duplicate": ("wall", "cpu_ns")}[name.partition(".")[0]]
        review = peaks.get(name, {}).get("review") or any(
            w[name].get("memory", {}).get("review") for w in extra)
        verdict[name] = judge([[w[name][k] for w in extra] for k in fields], review)
    files = {p.name: digest(p) for p in root.iterdir() if p.is_file()}
    return dict(files=files, packages=manifest["packages"], history=manifest["history"], quiet=quiet,
                delivery=delivery, extra=extra, peak=peaks, verdict=verdict)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("directory", type=Path)
    cli.add_argument("revision")
    args = cli.parse_args()
    report = audit(args.directory, args.revision)
    require(report == read(args.directory/"summary.json"), "summary or raw file mismatch")
    print(json.dumps(report["verdict"], indent=2, sort_keys=True))
