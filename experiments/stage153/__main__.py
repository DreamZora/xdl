"""Cross-check one native matrix against independent tests and clean snapshots."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import tomllib

from experiments.iteration.standalone import RUNTIME
from experiments.stage78lang import require
from .banks import oracle as banks
from .control import oracle as control
from .stream import oracle as stream

HERE = Path(__file__).resolve().parent


def sandbox(root, exe, static):
    cmd = ["bwrap", "--unshare-all", "--die-with-parent", "--clearenv"]
    for name in (() if static else RUNTIME):
        file = Path("/lib/x86_64-linux-gnu") / name
        dest = "/lib64/" + name if name.startswith("ld-") else file
        cmd += ["--ro-bind", file.resolve(strict=True), dest]
    cmd += ["--ro-bind", exe, "/xumi", "--bind", root, "/data", "--chdir", "/data", "/xumi"]

    def run(*args, error=None):
        out = subprocess.run([*cmd, *args], timeout=90, capture_output=True)
        if error is not None:
            require(out.returncode == 1 and not out.stdout, (args, out.stderr[:400]))
            diag = json.loads(out.stderr)
            require(diag["code"] == error, diag)
            return diag
        require(not out.returncode and not out.stderr, (args, out.stderr[:500]))
        return out.stdout if "--emit" in args else json.loads(out.stdout)

    return run


def targets(group):
    if group == "control":
        for name, n in [*control.SIZES.items(), ("external", 3)]:
            rows, _ = control.oracle(n)
            yield name, 4, n + (1 if name == "external" else 2), control.text(rows)
    if group == "banks":
        for name, args in banks.CASES.items():
            yield name, 3, 2 * args[0], banks.trace(*args)
    if group == "stream":
        for name, args in stream.CONFIGS.items():
            rows, _ = stream.oracle(*args)
            yield name, 3, args[1] + 1, stream.encode(rows)


def hardware(root, run, doc, item, old):
    params = doc.get("params", {}) | item.get("params", {})
    args = [item.get("source", doc["source"])]
    for key, value in params.items():
        args.extend(["-P", f"{key}={value}"])
    for lib in item.get("libs", doc["libs"]):
        args.extend(["--lib", lib])
    for fmt in ("v", "sv", "rtlil", "gates"):
        selected = run("project", "xumi.toml", "--config", item["name"], "--emit", fmt)
        direct = subprocess.check_output([old, *args, "--emit", fmt], cwd=root, timeout=90)
        require(selected == direct, (item["name"], fmt, "hardware export changed"))


def exercise(root, group, run, old):
    doc = tomllib.loads((root/"xumi.toml").read_text())
    command = ["project", "xumi.toml", "--matrix", "--cache", "cache"]
    first = run(*command)
    expected = list(targets(group))
    names = [x[0] for x in expected]
    require(first["format"] == "xumi-matrix-v1" and first["order"] == names
            and first["baseline"] == names[0], names)
    cases = first["configs"]
    for (name, defs, children, text), item in zip(expected, doc["config"], strict=True):
        test, = item.get("tests", doc["tests"]).items()
        require(item["name"] == name and (root/test[1]).read_text() == text, name)
        tested = len(text.splitlines())
        row = cases[name]
        unit = row["units"]["@root"]
        delta = row["comparison"]
        metrics = delta["new"]["metrics"]
        require((metrics["definitions"], metrics["instances"]) == (defs, children), metrics)
        require(delta["changed"] == (name != names[0]), (name, delta["changed"]))
        require(unit["traces"][test[0]]["checked"] == tested and unit["state"] == "rebuilt", name)
        require(not (name != names[0] and not row["from_previous"]), name)
        clean = run("project", "xumi.toml", "--config", name)["units"]["@root"]
        require(unit == clean, (group, name, "clean mismatch"))
        if old:
            hardware(root, run, doc, item, old)
        print(group, name, children, tested, "reused", row["elaboration"]["reused"], flush=True)

    if group == "control":
        require(cases["external"]["elaboration"]["reused"] == ["grant", "bucket"], "external reuse")
        # Only the last entry uses the IP implementation.
        path = root/"ip/head_counter.xum"
        revision = path.read_text()
        path.write_text("// replacement revision\n" + revision)
        edited = run(*command)["configs"]
        for name, row in edited.items():
            state = row["units"]["@root"]["state"]
            require(state == ("rebuilt" if name == "external" else "reused"), (name, state))
        require(edited["external"]["since_last_pass"]["units"]["@root"]["files"]
                == ["ip/head_counter.xum"], "wrong invalidation")
        path.write_text(revision)
        run(*command)

    fault, idx, signal, want, got, file, original, broken = {
        "control": ("external", 5, "value", 9, 7, "ip/head_counter.xum", "saved +%", "saved -%"),
        "banks": ("default", 35, "total", 2985, 1111, "mac.xum", "acc +%", "acc -%"),
        "stream": ("default", 17, "dst_payload", 31, 15, "byte_stuff.xum", "cat(tail,", "cat(zero,")
    }[group]
    history = root/"cache/matrix.json"
    previous = history.read_bytes()
    path = root/file
    saved = path.read_text()
    require(saved.count(original) == 1, file)
    path.write_text(saved.replace(original, broken))
    failure = run(*command, error="E_MISMATCH")
    require(failure["config"] == fault and failure["completed"] == names[:names.index(fault)], fault)
    event = failure["diagnostic"]["event"]
    require((event["index"], event["signal"], event["expected"], event["actual"], event["phase"])
            == (idx, signal, want, got, "after"), event)
    require(history.read_bytes() == previous, "failed run replaced history")
    path.write_text(saved)
    restored = run(*command)
    for name in names:
        row = restored["configs"][name]
        unit = row["units"]["@root"]
        require(row["since_last_pass"] == {} and row["comparison"] == cases[name]["comparison"], name)
        require(unit == cases[name]["units"]["@root"] | {"state": "reused"}, name)
    print(group, fault, file, idx, signal, want, got, "recovered", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--static", action="store_true", help="mount no runtime libraries")
    parser.add_argument("--baseline", type=Path, help="compare selected exports to a frozen compiler")
    options = parser.parse_args()
    for group in ("control", "banks", "stream"):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            for path in (HERE/group).rglob("*"):
                if path.suffix in (".xum", ".toml", ".jsonl"):
                    out = root / path.relative_to(HERE/group)
                    out.parent.mkdir(exist_ok=True)
                    shutil.copyfile(path, out)
            exercise(root, group, sandbox(root, options.compiler.resolve(strict=True), options.static),
                     options.baseline.resolve(strict=True) if options.baseline else None)
