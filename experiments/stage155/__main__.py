"""Check the external client and the actual xumi compatibility path offline."""
import argparse
import json
from pathlib import Path
from shutil import copyfile, copytree
import subprocess
from tempfile import TemporaryDirectory

from experiments.stage133bind.sandbox import isolate, libs

HERE = Path(__file__).resolve().parent
SUITE = HERE.parent / "stage133packages"
CHECK = ("compat", "check", "project.toml", "--project")


def require(ok, context):
    if not ok:
        raise ValueError(context)


def isolated(compiler, work, static):
    if static:
        require(not libs([compiler]), "expected a fully static executable")
    prefix = isolate(compiler, work)

    def run(*args, error=None, requests=None, task=False):
        mounts = ["--proc", "/proc", "--dev", "/dev"] if task else []
        data = "" if requests is None else "".join(json.dumps(r) + "\n" for r in requests)
        result = subprocess.run([*prefix, *mounts, "/xumi", *args], text=True, input=data,
                                capture_output=True, timeout=60)
        # This suite sends one mixed V1 batch. Its first two requests must fail.
        expected = int(error is not None or requests is not None)
        require(result.returncode == expected, (args, result.returncode, result.stderr[:500]))
        if error:
            reply = json.loads(result.stderr)
            require(not result.stdout and reply["code"] == error, reply)
            return reply
        require(not result.stderr, (args, result.stderr))
        if requests is not None:
            return list(map(json.loads, result.stdout.splitlines()))
        if "--emit" in args:
            return result.stdout
        return json.loads(result.stdout)

    return run


def sessions(work, run):
    description = run("compat", "describe")
    require(description["format"] == "xumi-compat-v1" and description["status"] == "available",
            description)
    (work / "future.toml").write_text("session = [8]\n")
    rejected = run("compat", "check", "future.toml", "--project", "absent.toml", error="E_COMPAT")
    require(rejected["interface"] == "session" and rejected["requested"] == [8], rejected)

    request = dict(version=1, top="new/LimitStage.xum", library_roots=["new/stdlib"],
                   sim="new/short.jsonl")
    future, mixed, good = run("--session-v1", requests=[
        request | dict(version=8), request | dict(library_roots=["old/stdlib"]), request,
    ])
    for reply, code in ((future, "E_REQUEST"), (mixed, "E_VISIBILITY")):
        diag = reply["diagnostic"]
        require(not reply["ok"] and diag["code"] == code, diag)
        require(set(description["diagnostic_fields"]) <= diag.keys(), diag)
    diag = mixed["diagnostic"]
    require(diag["instance"] == "LimitStage.limit" and diag["primary"] == {
        "file": "new/LimitStage.xum", "line": 11, "column": 22, "end_column": 36,
    }, diag)
    rows = list(map(json.loads, (work / request["sim"]).read_text().splitlines()))
    trace = [dict(sample=i, before=row.get("before"), after=row["expect"])
             for i, row in enumerate(rows, start=1)]
    trace.append(dict(status="ok", samples=10, checked=10, engine="interpreter"))
    require(good["ok"] and good["trace"] == trace, "V1 did not recover with the original trace")


def extensions(work, run):
    copytree("extensions/ice40/io", work / "legacy")
    copytree(SUITE / "recipe", work / "recipe")
    for name in ("mask.xum", "expected.jsonl"):
        copyfile(SUITE / name, work / name)

    def select(root, schema):
        lock = root + ".lock"
        run("extensions", "--extension", root, "--write-lock", lock)
        check = ["compat", "check", "tasks.toml", "--extension", root, "--extension-lock", lock]
        selected = run(*check)["selected"]
        require(selected["extension"] == selected["extension_lock"] == schema, selected)
        return check

    run(*select("legacy", 1), "--task", "ice40.io:replay", error="E_LEGACY")
    task = "lab.mask:check"
    check = [*select("recipe", 2), "--task", task]
    recipe = work / "recipe/test.jsonl"
    original = recipe.read_bytes()
    recipe.write_bytes(original + b"\n")
    run(*check, error="E_LOCK")
    recipe.write_bytes(original)
    result = run(*check)
    require(result["resolved_tasks"] == [task] and result["extension_lock_checked"], result)
    require(result["selected"]["task"] == 2 and result["selected"]["task_report"] == 1, result)
    site = work / "logic"
    require(not site.exists(), "inspection unexpectedly produced task files")
    result = run("extensions", "--extension", "recipe", "--locked", "recipe.lock", "--run", task,
                 "--trust", "--input", "source=mask.xum", "--input", "trace=expected.jsonl",
                 "-P", "M=1", "--out", "logic", task=True)
    require(result["format"] == "xumi-task-v1" and result["task"] == task, result)
    require(json.loads((site / "task.json").read_bytes()) == result, "task report changed")
    require((site / "result.jsonl").read_bytes() == (work / "expected.jsonl").read_bytes(),
            "Mask(3, 1) did not return 2")


def snapshots(work, run):
    units = {}
    for name, modules in [("old", ["XExtend", "XNarrow", "XStored"]),
                          ("new", ["extend", "narrow", "stored"])]:
        manifest = f"{name}/xumi.toml"
        run("project", manifest, "--write-lock")
        report = run(*CHECK, manifest)
        unit = run("project", manifest, "--locked", "--cache", "cache")["units"]["@root"]
        require(report["project"]["traces"] == unit["traces"], report)
        require(unit["traces"]["suite"]["checked"] == 10 and unit["state"] == "rebuilt", unit)
        require(unit["instantiated"] == ["LimitStage.xum", *(f"stdlib/std/{m}.xum" for m in modules)],
                unit["instantiated"])
        units[name] = unit
        (work / name / "private.txt").write_text("unrelated input")
    require(units["old"]["key"] != units["new"]["key"], "stale cache identity")
    for field in ("signature", "traces"):
        require(units["old"][field] == units["new"][field], field)
    return units


def broken(work, run):
    migrate = ("compat", "migrate", "old", "new", "xumi.toml", "--out", "site")
    lock = work / "new/xumi.lock"
    saved = lock.read_bytes()
    copyfile(work / "old/xumi.lock", lock)
    run(*CHECK, "new/xumi.toml", error="E_LOCK")
    run(*migrate, error="E_LOCK")
    lock.write_bytes(saved)
    require(not (work / "site").exists(), "stale lock published")
    stimulus = work / "new/short.jsonl"
    raw = stimulus.read_bytes()
    stimulus.write_bytes(raw.replace(b'"data_out":127', b'"data_out":126', 1))
    error = run(*CHECK, "new/xumi.toml", error="E_MISMATCH")
    event = error["diagnostic"]["event"]
    require((event["index"], event["signal"], event["expected"], event["actual"])
            == (2, "data_out", 126, 127), event)
    run(*migrate, error="E_MISMATCH")
    require(not (work / "site").exists(), "bad replay published")
    stimulus.write_bytes(raw)
    require(run(*migrate)["status"] == "migrated", "migration failed")


def relocate(work, run, units):
    install = (work / "site").rename(work / "搬迁 A")
    for name in ("new", "old"):
        (work / name).rename(work.parent / name)
    require(not list(install.rglob("private.txt")), "unexpected package files")
    entry = "搬迁 A/active/xumi.toml"
    active = install / "active"
    require((active / "stdlib/std/round_even.xum").is_file(), "uninstantiated member dropped")
    require(not (active / "stdlib/std/stream.xum").exists(), "unrelated library copied")
    library = active / "stdlib/std/narrow.xum"
    saved = library.read_bytes()
    library.write_bytes(saved + b"\n")
    run(*CHECK, entry, error="E_LOCK")
    library.write_bytes(saved)
    cached = ("project", entry, "--locked", "--cache", "cache")
    cache = work / "cache" / (units["new"]["key"] + ".json")
    broken = b'{"result":{}}'
    cache.write_bytes(broken)
    run(*cached, error="E_CACHE")
    require(cache.read_bytes() == broken, "damaged cache silently overwritten")
    cache.unlink()
    require(run(*cached)["units"]["@root"] == units["new"], "repaired cache drift")
    for name in ("new", "old"):
        want = units[name]
        require(run("project", entry, "--locked")["units"]["@root"] == want, name)
        require(run(*cached)["units"]["@root"] == want | {"state": "reused"}, name)
        for file in ("LimitStage.xum", "xumi.lock"):
            require((active / file).read_bytes() == (work.parent / name / file).read_bytes(), file)
        if name == "new":
            require(run("compat", "rollback", install.name)["status"] == "rolled_back", "rollback")


def configured(work, run):
    # Only one named configuration changes. Both the unused-by-default
    # implementation and the non-uniform stimulus files must relocate.
    names = ["default", "irregular", "stress", "external"]
    for version in ("before", "after"):
        root = work / version
        copytree(HERE.parent / "stage153/control", root)
        if version == "after":
            copyfile(root / "head_counter.xum", root / "ip/head_counter.xum")
        run("project", f"{version}/xumi.toml", "--write-lock")
    (work / "matrix.toml").write_text("project=[1]\nmatrix=[1]\n")
    check = ("compat", "check", "matrix.toml", "--project", "after/xumi.toml")
    result = run(*check)
    require(result["project"]["configs"] == sorted(names), result)
    model = work / "after/ip/head_counter.xum"
    original = model.read_text()
    model.write_text(original.replace("drive q = count.q", "drive q = 0"))
    rejected = run(*check, error="E_MISMATCH")
    require(rejected["config"] == "external", rejected)
    model.write_text(original)
    output = run("compat", "migrate", "before", "after", "xumi.toml", "--out", "counters")
    require(output["configs"] == sorted(names), output)
    for version in ("before", "after"):
        (work / version).rename(work.parent / version)
    for current in ("after", "before"):
        active = work / "counters/active"
        file = "ip/head_counter.xum"
        require((active / file).read_bytes() == (work.parent / current / file).read_bytes(), current)
        require(not (active / "ip/external.v").exists(), "unselected external input")
        report = run("project", "counters/active/xumi.toml", "--locked", "--matrix")
        require(report["order"] == names, "configuration order")
        steps = [report["configs"][name]["units"]["@root"]["traces"]["counters"]["checked"]
                 for name in names]
        require(steps == [94, 99, 285, 94], steps)
        if current == "after":
            run("compat", "rollback", "counters")
    print("configured counters: 4 entries x 2 versions; external-only fault rejected")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--static", action="store_true", help="require a self-contained binary")
    args = parser.parse_args()
    compiler = args.compiler.resolve(strict=True)
    with TemporaryDirectory(prefix="xumi compat ") as tmp:
        work = Path(tmp) / "pair"
        subprocess.run(["sh", HERE / "prepare.sh", work], check=True)
        for file in ("project.toml", "tasks.toml"):
            copyfile(HERE / file, work / file)
        run = isolated(compiler, work, args.static)
        sessions(work, run)
        extensions(work, run)
        configured(work, run)
        units = snapshots(work, run)
        # This external client runs on the build host, not inside xumi's namespace.
        result = subprocess.run(["sh", HERE / "build.sh", compiler, work / "old", work / "new",
                                 Path(tmp) / "client"], capture_output=True, text=True, timeout=90)
        require(result.returncode == 0, result.stderr)
        require(result.stdout == run("project", "new/xumi.toml", "--locked", "--emit", "sv"),
                "external client changed SystemVerilog")
        broken(work, run)
        relocate(work, run, units)
        print("LimitStage: old to new and back, 10 cycles; V1 diagnostics, locks, cache and task recovered")


if __name__ == "__main__":
    main()
