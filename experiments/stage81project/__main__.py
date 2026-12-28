"""Rebuild after positive and negative edits in one tree and in clean directories."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess

from . import (ARTIFACTS, CWD, EXAMPLE, FILES, HELPER, HERE, LOCK, MODEL, RULE, TOP,
               box, clone, digest, make, require, session, tools)
from .binding import inspect
from .oracle import frames, hardware


def validate_failure(name, result, hot, code):
    require(not hot["ok"] and "artifacts" not in hot and result.returncode == 2, name)
    issue = hot["diagnostic"]
    require(issue["code"] == code and code in result.stderr, (name, issue, result.stderr))
    primary = issue["primary"]
    if code == "E_EXTENSION":
        require(primary is None and CWD+"/missing" in result.stderr, name)
    elif code == "E_LOCK":
        require(primary["file"] == LOCK and "status.lock: E_LOCK:" in result.stderr, name)
    else:
        start, end, pos = dict(E_NAME=(30, 37, 2), E_IMPORT=(8, 19, 1), E_LIBRARY=(8, 19, 1),
                               E_MISMATCH=(22, 31, 26) if name == "ignore_ready" else (29, 30, 27))[code]
        source = RULE if code == "E_NAME" else TOP
        require(primary == dict(file=source, line=pos, column=start, end_column=end), issue)
        require(f"{source}:{pos}:{start}: {code}" in result.stderr and
                f"(end column {end})" in result.stderr, result.stderr)
    if code == "E_NAME":
        require(issue["instance"] == "FrameCheck.check" and
                issue["secondary"] == dict(file=TOP, line=18, column=14, end_column=19), issue)
    if code == "E_MISMATCH":
        event = issue["event"]
        signal, sample = ("done", 3) if name == "ignore_ready" else ("bad", 4)
        require(event["signal"] == signal and event["index"] == issue["secondary"]["line"] == sample
                and event["phase"] == "after", issue)
    return dict(code=code, primary=primary, secondary=issue["secondary"], event=issue["event"])


def audit(prefix, work):
    project = clone(EXAMPLE, work/"existing")
    report = {}
    with session(prefix, project) as live:
        def visit(name, mode="even", *, code=None, root=None, extra=None, package="status", test=False):
            clean = clone(project, work/name)
            root = root or "libs/"+mode
            flags = [f"MODE={mode}", f"ROOT={root}", f"PACKAGE={package}"]
            if extra:
                flags.append(f"EXTRA_ROOT={extra}")
            request = dict(version=1, top=TOP, libs=[HELPER], library_roots=[root]+([extra] if extra else []),
                           extensions=[package], extension_lock=LOCK, sim=f"vectors/{mode}.jsonl", emit=ARTIFACTS)
            one = make(prefix, project, *flags)
            two = make(prefix, clean, *flags)
            require((one.returncode, one.stderr, one.stdout) == (two.returncode, two.stderr, two.stdout),
                    (name, "different Make result"))
            current = live(request)
            with session(prefix, clean) as isolated:
                fresh = isolated(request)
            if code:
                require(current == fresh, f"{name}: different diagnostics")
                require(all(not (tree/"build/verified").exists() for tree in (project, clean)),
                        f"{name}: stale success")
                report[name] = validate_failure(name, one, current, code)
                return
            require(current["ok"] and fresh["ok"] and one.returncode == 0, (name, one.stderr))
            for field in ("trace", "artifacts", "version", "top"):
                require(current[field] == fresh[field], f"{name}: stale {field}")
            result = project/"build"
            for file in FILES:
                require((result/file).read_bytes() == (clean/"build"/file).read_bytes(), (name, file))
            outputs = current["artifacts"]
            traces = [json.loads(line) for line in (result/"trace.jsonl").read_text().splitlines()]
            require((result/"verified").read_text() == mode+"\n" and current["trace"] == traces, name)
            require(json.loads((result/"sources.json").read_bytes()) == outputs["source-graph"], name)
            device = json.loads((result/"binding.json").read_bytes())
            require(json.loads((project/LOCK).read_bytes()) == outputs["extension-lock"] == device["lock"], name)
            summary = dict(mode=mode, artifacts={file: digest(result/file) for file in FILES},
                           lines=inspect(project, device, outputs))
            if test:
                evidence, coverage = frames(project, mode)
                summary["coverage"] = coverage
                summary["edges"] = len(evidence)
                data = "".join(json.dumps(row if row["before"] is not None else
                                          {"inputs": row["inputs"], "expect": row["expect"]},
                                          sort_keys=True)+"\n" for row in evidence)
                req = [TOP, "--lib", HELPER, "--library-root", root, "--extension", package,
                       "--extension-lock", LOCK, "--sim", "-"]
                raw = subprocess.run(box(prefix, project, "xdl", *req), input=data, text=True,
                                     capture_output=True, timeout=20)
                require(raw.returncode == 0, raw.stderr)
                rows = [json.loads(line) for line in raw.stdout.splitlines()]
                require(rows.pop() == dict(checked=len(evidence), engine="interpreter",
                                           samples=len(evidence), status="ok"), "partial simulation")
                require(rows[:12] == traces[:12] and all(row["before"] == oracle["before"] and
                        row["after"] == oracle["expect"] and row["sample"] == n
                        for n, (row, oracle) in enumerate(zip(rows, evidence, strict=True), 1)), "bad trace")
                summary["stimulus"] = sha256(data.encode()).hexdigest()
                summary["hardware"] = hardware(project, work/(name+"-rtl"), evidence,
                                                faulty=name == "accepted_model")
            report[name] = summary

        visit("first", test=True)
        visit("odd", "odd", test=True)
        visit("conflict", extra="libs/odd", code="E_LIBRARY")
        visit("unknown", root="missing", code="E_IMPORT")
        visit("no_package", package="missing", code="E_EXTENSION")
        visit("old_vectors", root="libs/odd", code="E_MISMATCH")
        visit("recovered")
        for file, before, change, label, expected in (
            (RULE, "total ^ sent", "total ^ missing", "bad_member", "E_NAME"),
            (TOP, "valid & ready", "valid", "ignore_ready", "E_MISMATCH"),
        ):
            original = (project/file).read_text()
            require(original.count(before) == 1, file)
            (project/file).write_text(original.replace(before, change))
            visit(label, code=expected)
            (project/file).write_text(original)
            visit(label+"_back")
        model = (project/MODEL).read_text()
        old = digest(project/LOCK)
        (project/MODEL).write_text(model.replace("if (CLR)", "if (CLR && SAVE)"))
        visit("stale", code="E_LOCK")
        require(digest(project/LOCK) == old, "unexpected lock replacement")
        require(make(prefix, project, "lock").returncode == 0 and digest(project/LOCK) != old,
                "missing explicit relock")
        visit("accepted_model", test=True)
        (project/MODEL).write_text(model)
        visit("restored_with_new_lock", code="E_LOCK")
        require(make(prefix, project, "lock").returncode == 0 and digest(project/LOCK) == old,
                "cannot restore initial lock")
        visit("final", test=True)
    for step in ("recovered", "bad_member_back", "ignore_ready_back", "final"):
        require(report[step]["artifacts"] == report["first"]["artifacts"], step)
    require(report["final"] == report["first"], "hardware changed after restore")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    compiler = args.compiler.resolve(strict=True)
    require(not args.out.resolve().is_relative_to(EXAMPLE), "select an output outside the example")
    args.out.mkdir(parents=True)
    exe = args.out.resolve()/"xdl"
    exe.write_bytes(compiler.read_bytes())
    exe.chmod(0o755)
    prefix = tools(exe)
    inputs = {p.relative_to(EXAMPLE).as_posix(): digest(p) for p in EXAMPLE.rglob("*")
              if p.is_file() and "build" not in p.relative_to(EXAMPLE).parts}
    result = dict(compiler=digest(exe), inputs=inputs, steps=audit(prefix, args.out.resolve()),
                  make=subprocess.check_output(["make", "--version"], text=True).splitlines()[0],
                  iverilog=subprocess.run(["iverilog", "-V"], text=True,
                                          check=True, capture_output=True).stdout.splitlines()[0])
    (args.out/"results.json").write_text(json.dumps(result, indent=2, sort_keys=True)+"\n")
    if args.compare:
        saved = json.loads((HERE/"results.json").read_bytes())
        require(result == dict(saved, compiler=result["compiler"]), "project replay changed")
    print(result["compiler"], len(result["steps"]), "steps")


if __name__ == "__main__":
    main()
