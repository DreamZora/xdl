"""Replay one live package sequence and compare against isolated cold processes."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from xumi_tools.coverage import require
from xumi_tools.project import build, digest, encoded, ProjectError, resolve
from . import HERE, IMAGE, LEAF, WORKSPACE, oracle
from .rtl import replay


def check_reuse(name, entry):
    front = ["signal$level$$Threshold", "Measure"]
    back = ["stream$slot$$Buffer", "Events"]
    parts = {
        "initial": front + back + ["Capture"],
        "strict": front + ["Capture"],
        "image": ["Measure", "Capture"],
        "relocate": back + ["Capture"],
    }
    units = {"initial": ["events", "measure", "@root"],
             "strict": ["measure", "@root"], "image": ["measure", "@root"],
             "relocate": ["events", "@root"], "budget": ["@root"]}
    want = parts.get(name.removesuffix("_back"), [])
    require(entry["rebuilt"] == units.get(name, []) and entry["definitions"] == want
            and entry["plan_reused"] == (not want)
            and entry["timing_rebound"] == (bool(want) or name.startswith("budget")),
            (name, entry))


def edits(root):
    yield "initial", {}
    yield "repeat", {}
    for name, path, before, after, options in (
        ("strict", LEAF, ">= limit", "> limit", dict(strict=True)),
        ("image", IMAGE, "20\n", "21\n", dict(image=True)),
        ("budget", "budget.xumt", "max 2ns", "max 3ns", {}),
        ("error", LEAF, ">= limit", ">= missing", {}),
    ):
        file = root/path
        original = file.read_text()
        require(original.count(before) == 1, path)
        file.write_text(original.replace(before, after))
        yield name, options
        file.write_text(original)
        yield name+"_back", {}
    old = root/"events/lib/stream"
    new = root/"events/extra/stream"
    old.rename(new)
    cell = new/"Buffer.xum"
    code = cell.read_text()
    cell.write_text(code.replace("? data_in : saved", "? (data_in ^ 1) : saved"))
    yield "relocate", dict(invert=True)
    cell.write_text(code)
    new.rename(old)
    yield "relocate_back", {}


def rejection(root, exe, cache, code, *, update=False):
    lock = root/"xumi.lock"
    original = lock.read_bytes()
    pair = []
    for location in (cache, None):
        try:
            build(root/"xumi.toml", exe, cache=location, locked=not update, write_lock=update)
        except ProjectError as exc:
            require(exc.code == code, (exc, code))
            pair.append((str(exc), exc.context))
        else:
            raise AssertionError(f"missed {code}")
        require(lock.read_bytes() == original, "failure rewrote lock")
    require(pair[0] == pair[1], "different cold failure")
    return pair[0][1]


def build_pair(root, exe, cache, update):
    manifest = root/"xumi.toml"
    hot = build(manifest, exe, cache=cache, write_lock=update, locked=not update)
    cold = build(manifest, exe, locked=True)
    states = {k: u.pop("state") for k, u in hot.report["units"].items()}
    for u in cold.report["units"].values():
        require(u.pop("state") == "rebuilt", "cold cache")
    require(hot == cold, "different project artifacts")
    require(set(states) == {"measure", "events", "@root"}
            and set(states.values()) <= {"rebuilt", "reused"}, states)
    return hot, [k for k, state in states.items() if state == "rebuilt"]


def session_request(root, exe):
    unit = resolve(root/"xumi.toml", compiler=exe)
    return dict(version=1, top=unit.relative(unit.source), libraries=unit.library_paths(),
                libs=[unit.relative(f) for f in unit.libs], images=unit.image_paths(),
                timing=[unit.relative(f) for f in unit.timing],
                emit=["sv", "v", "timing", "source-graph"], sim="trace.jsonl")


def ask(process, exe, root, request, bad=False):
    data = (json.dumps(request)+"\n").encode()
    process.stdin.write(data)
    process.stdin.flush()
    result = json.loads(process.stdout.readline())
    cold = subprocess.run([exe, "--session-v1"], cwd=root, input=data,
                          capture_output=True, timeout=20)
    require(cold.returncode == int(bad) and not cold.stderr, cold.stderr)
    other = json.loads(cold.stdout)
    require(result["ok"] == other["ok"] == (not bad), result.get("diagnostic"))
    if bad:
        require(other == result, "different V1 diagnostics")
        return result["diagnostic"]
    require(other["artifacts"] == result["artifacts"] and other["trace"] == result["trace"],
            "different V1 results")
    return result


def check_reply(name, reply, project, rows):
    artifacts = reply["artifacts"]
    require(all(project.artifacts[k] == artifacts[k] for k in ("sv", "v", "timing")), name)
    graph = {r["key"]: r["path"] for r in artifacts["source-graph"]["bindings"]}
    slot = "extra" if name == "relocate" else "lib"
    require(graph == project.report["libraries"] == {
        "signal.level": "measure/lib/signal/level.xum",
        "stream.slot": f"events/{slot}/stream/slot.xum"}, graph)
    timing = artifacts["timing"]
    limits = {row["port"]: row["max_ns"] for row in timing["io_budgets"]}
    require(not timing["unconstrained_io"] and timing["sta"] == "not_run"
            and limits["record_out"] == ("3" if name == "budget" else "2"), limits)
    trace = reply["trace"]
    require(trace[-1] == dict(samples=len(rows), status="ok", checked=len(rows),
                              engine="interpreter"), "truncated trace")
    for i, (ref, step) in enumerate(zip(rows, trace[:-1], strict=True), 1):
        require(step == dict(sample=i, after=ref["expect"], before=ref.get("before")),
                (name, i, step, ref))
    return sha256(encoded(trace)).hexdigest()


def run(exe, ivl):
    with TemporaryDirectory(prefix="capture ") as tmp:
        root = shutil.copytree(WORKSPACE, Path(tmp)/"project")
        cache = Path(tmp)/"cache"
        lock = root/"xumi.lock"
        original = lock.read_bytes()
        history, failure = {}, {}
        command = [exe, "--session-v1"]
        with subprocess.Popen(command, cwd=root, stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE) as live:
            for name, options in edits(root):
                rows = list(oracle(**options))
                (root/"trace.jsonl").write_text("".join(json.dumps(r)+"\n" for r in rows))
                update = name in ("strict", "image", "relocate", "error")
                if update:
                    failure[name] = rejection(root, exe, cache, "E_LOCK")["changed"]
                if name.endswith("_back"):
                    lock.write_bytes(original)
                req = session_request(root, exe)
                if name == "error":
                    error = rejection(root, exe, cache, "E_NAME", update=True)
                    issue = ask(live, exe, root, req, True)
                    require(error["unit"] == "measure" and issue["code"] == "E_NAME" and
                            issue["instance"] == "Capture.filter.compare" and
                            issue["primary"] == dict(file=LEAF, line=2, column=27, end_column=34),
                            issue)
                    history[name] = issue
                    continue
                project, rebuilt = build_pair(root, exe, cache, update)
                reply = ask(live, exe, root, req)
                trace = check_reply(name, reply, project, rows)
                entry = dict(rebuilt=rebuilt, definitions=reply["rebuilt"],
                             plan_reused=reply["plan_reused"], timing_rebound=reply["timing_rebound"],
                             samples=len(rows), trace=trace,
                             artifacts=project.report["units"]["@root"]["sha256"])
                check_reuse(name, entry)
                history[name] = entry
                if name.endswith("_back") or name == "repeat":
                    require(not rebuilt and all(entry[k] == history["initial"][k]
                                               for k in ("trace", "artifacts")), name)
                if name in ("initial", "strict", "image", "relocate"):
                    replay(root, project.artifacts, rows, ivl)
                    entry["rtl"] = {"v": len(rows), "sv": len(rows)}
            live.stdin.close()
            require(live.wait(timeout=10) == 1 and not live.stderr.read(), "V1 exit")
        extra = root/"measure/extra/signal"
        extra.mkdir()
        duplicate = extra/"level.xum"
        duplicate.write_bytes((root/"measure/lib/signal/level.xum").read_bytes())
        rejection(root, exe, cache, "E_LIBRARY")
        duplicate.unlink()
        unit = root/"events/xumi.toml"
        previous = unit.read_text()
        unit.write_text(previous.replace('["lib", "extra"]', '["extra"]'))
        rejection(root, exe, cache, "E_IMPORT")
        unit.write_text(previous)
        restored, changed = build_pair(root, exe, cache, False)
        require(not changed and lock.read_bytes() == original and
                restored.report["units"]["@root"]["sha256"] == history["initial"]["artifacts"],
                "cache recovery")
    return dict(compiler=digest(exe), lock=sha256(original).hexdigest(), stale=failure,
                conflict="E_LIBRARY", absent="E_IMPORT", sequence=list(history), history=history)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", required=True, type=Path)
    parser.add_argument("--ivl-dir", type=Path)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    report = run(args.compiler.resolve(strict=True), args.ivl_dir and args.ivl_dir.resolve())
    if args.check:
        require(report == json.loads((HERE/"results.json").read_text()), "different replay")
    print(encoded(report).decode(), end="")
