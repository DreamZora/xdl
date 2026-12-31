"""Check xumi in a fresh mount namespace with no project tool, interpreter or SDK."""
import argparse
from contextlib import chdir, redirect_stdout
from hashlib import sha256
import io
import json
from pathlib import Path
from shutil import copy2, copytree
import subprocess
from tempfile import TemporaryDirectory

from xumi_tools.extensions import resolve
from xumi_tools.extensions.__main__ import command
from ..stage54bind import EXAMPLE, ICE, LOCAL, predict, stimuli
from ..stage54perf.fixture import LIBS, LONG, PACKAGES, expected, line, require, sources


def digest(data):
    return sha256(data).hexdigest()


def runtimes(exe):
    """Only bind the individual paths the host linker resolves for this trusted binary."""
    result = subprocess.check_output(["ldd", exe], text=True)
    paths = [word for word in result.split() if word.startswith("/")]
    require(paths and "not found" not in result, result)
    require(all(".so" in Path(p).name and "python" not in p.lower() for p in paths), paths)
    return paths


def isolated(work, exe, paths):
    prefix = ["bwrap", "--unshare-all", "--die-with-parent", "--clearenv",
              "--ro-bind", exe, "/xumi", "--ro-bind", work, "/work"]
    for path in paths:
        prefix += ["--ro-bind", path, path]
    prefix += ["--chdir", "/work", "/xumi"]

    def invoke(*args, error=None, model_notice=False):
        run = subprocess.run([*prefix, *args], capture_output=True, timeout=60)
        if error:
            require(run.returncode != 0 and error.encode() in run.stderr and not run.stdout,
                    (error, args, run.returncode, run.stderr[:500]))
        else:
            expected = (b"Xumi behavior" in run.stderr and b"Physical verification not run" in run.stderr
                        if model_notice else not run.stderr)
            require(run.returncode == 0 and run.stdout and expected,
                    (args, run.returncode, run.stderr[:500]))
        return run.stdout
    return invoke


def bank(work):
    copy2(EXAMPLE / "Bank.xum", work)
    copytree(LOCAL, work / "local cells")
    copytree(ICE, work / "器件 𠀀")
    vectors = stimuli()
    rows = predict(vectors)
    sim = [dict(inputs=v, expect=r["after"]) for v, r in zip(vectors, rows)]
    events = []
    for v, row in zip(vectors, rows):
        before = row["before"] or dict(q_l=None, q_r=None, grant=None, product=v["a"]*v["b"])
        events.extend([dict(inputs=dict(v, clk=0), expect=before),
                       dict(inputs=dict(v, clk=1), expect=row["after"])])
    for name, trace in (("sim", sim), ("events", events)):
        (work / f"{name}.jsonl").write_bytes(b"".join(map(line, trace)))
    rows.append(dict(checked=48, engine="interpreter", samples=48, status="ok"))
    edges = [dict(after=e["expect"], event=i) for i, e in enumerate(events, 1)]
    edges.append(dict(checked=96, engine="interpreter", events=96, status="ok"))
    return "Bank.xum", ["local cells", "器件 𠀀"], {"local.cells.logic": "local cells/Logic.xum"}, {
        "sim": rows, "events": edges}, work / "local cells/LabReg.v"


def product(work):
    leaf = sources(work, True)
    (work / "long.jsonl").rename(work / "sim.jsonl")
    return "Product.xum", PACKAGES[:1], LIBS, {"sim": expected(LONG)}, leaf


def exercise(work, compiler, paths, prepare, jit):
    top, roots, files, traces, changed = prepare(work)
    invoke = isolated(work, compiler, paths)
    exact = [s for k, v in files.items() for s in ("--library", f"{k}=/work/{v}")]
    packages = [s for folder in roots for s in ("--extension", folder)]
    lock = work / "extensions.lock"
    # Host-side Python reference. No Python files or tools are mounted for xumi.
    content = json.dumps(resolve(roots, base=work).lock(), sort_keys=True, indent=2) + "\n"
    lock.write_bytes(content.encode())
    invoke(top, "--emit", "sv", error="E_IMPORT")
    exported = invoke(top, *packages, "--emit", "extension-lock")
    require(json.loads(exported) == json.loads(content), "external lock differs")
    # Reverse the roles. The old Python CLI must also consume the actual Rust bytes,
    # even for non-ASCII directories, without an intermediate parse and rewrite.
    (work / "rust.lock").write_bytes(exported)
    with chdir(work), redirect_stdout(io.StringIO()) as output:
        status = command([*packages, "--locked", "rust.lock"])
    require(status == 0 and output.getvalue() == content, "Python CLI rejected Rust lock")
    locked = [s for folder in reversed(roots) for s in ("--extension", "/work/" + folder)]
    locked.extend(["--extension-lock", lock.name])
    modes = {kind: ["--emit", kind] for kind in ("v", "sv", "rtlil", "gates")}
    modes.update({key: ["--" + key, key + ".jsonl"] for key in traces})
    if jit:
        modes["orc"] = [*modes["sim"], "--engine", "orc"]
        traces["orc"] = [*traces["sim"][:-1], dict(traces["sim"][-1], engine="orc")]
    else:
        invoke(top, *locked, *modes["sim"], "--engine", "orc", error="E_TARGET")
    record = dict(lock=digest(content.encode()), outputs={}, physical={}, checked_models=[])
    for key, mode in modes.items():
        model = invoke(top, *exact, *mode)
        require(invoke(top, *packages, *mode) == model == invoke(top, *locked, *mode), (top, key))
        if key in traces:
            actual = [json.loads(row) for row in model.splitlines()]
            require(json.dumps(actual, sort_keys=True) == json.dumps(traces[key], sort_keys=True),
                    f"{top} {key}: independent trace mismatch")
            if top == "Bank.xum":
                invoke(top, *locked, "--device", "missing", *mode, error="E_SELECT")
                for device in ("lab", "ice40"):
                    requested = invoke(top, *locked, "--device", device, *mode, model_notice=True)
                    require(requested == model, f"{device}: Xumi model drift")
                    record["checked_models"].append([device, key])
        if top == "Bank.xum" and key in ("v", "sv"):
            physical = invoke(top, *locked, "--device", "lab", *mode)
            for cell in (b"LabReg", b"LabGate"):
                require(cell not in model and physical.count(cell) == 1, (key, cell))
            record["physical"][key] = digest(physical)
        record["outputs"][key] = digest(model)
    data = changed.read_bytes()
    changed.write_bytes(data + b"\n")
    invoke(top, *locked, "--emit", "sv", error="E_LOCK")
    invoke(top, *locked, *modes["sim"], error="E_LOCK")
    changed.write_bytes(data)
    restored = invoke(top, *locked, "--emit", "sv")
    require(digest(restored) == record["outputs"]["sv"], "restore failed")
    return record


def check(compiler, jit):
    paths = runtimes(compiler)
    require(any("libLLVM" in p for p in paths) == jit, "unexpected LLVM linkage")
    result = dict(sha256=digest(compiler.read_bytes()), size=compiler.stat().st_size,
                  runtime=sorted(Path(p).name for p in paths))
    for prepare in (bank, product):
        with TemporaryDirectory(prefix="xumi install ") as tmp:
            result[prepare.__name__] = exercise(Path(tmp), compiler, paths, prepare, jit)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--orc", type=Path, required=True)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    report = {name: check(path.resolve(strict=True), name == "orc")
              for name, path in (("default", args.compiler), ("orc", args.orc))}
    for key in ("bank", "product"):
        baseline = report["default"][key]
        other = report["orc"][key]
        require(baseline["physical"] == other["physical"] and baseline["lock"] == other["lock"]
                and baseline["outputs"].items() <= other["outputs"].items(), key)
    text = json.dumps(report, indent=2, sort_keys=True) + "\n"
    if args.out:
        args.out.write_text(text)
    print(text, end="")


if __name__ == "__main__":
    main()
