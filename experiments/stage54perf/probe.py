"""Measure complete protocol replies and validate all observations outside the clock."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from time import perf_counter_ns

from xumi_tools.project import encoded, resolve
from .fixture import LIBS, LONG, PACKAGES, SHORT, expected, line, requests, require

ENV = {"PATH": "/nonexistent"}
BASE, EDIT, REPLAY = expected(SHORT), expected(SHORT, True), expected(LONG)
WORDS = ["bench$base$ops$$Multiply", "bench$exec$ops$$Calculate", "Product"]


def observations(actual, expected_rows):
    # JSON booleans and numeric values must not compare equal by coercion.
    return json.dumps(actual, sort_keys=True) == json.dumps(expected_rows, sort_keys=True)


def check(raw, imported):
    modules = WORDS if imported else ["Product"]
    sv = {}
    for key, payload in raw.items():
        reply = json.loads(payload)
        if key == "error":
            diag = reply["diagnostic"]
            source = PACKAGES[1] + "/Multiply.xum" if imported else "Product.xum"
            require(reply["ok"] is False and diag["code"] == "E_NAME"
                    and "unknown_input" in diag["message"] and diag["primary"]["file"] == source
                    and diag["primary"]["line"] == (2 if imported else 11)
                    and diag["instance"] == ("Product.op.u" if imported else "Product"), diag)
            continue
        rebuilt = key in ("cold", "edit", "restore")
        require(reply["ok"] is True and reply["top"] == "Product" and
                reply["rebuilt"] == (modules if rebuilt else []) and
                reply["reused"] == ([] if rebuilt else modules) and
                reply["plan_reused"] == (key in ("repeat", "replay")), f"reuse: {key} {payload[-300:]}")
        if key != "cold":
            trace = REPLAY if key == "replay" else EDIT if key in ("edit", "repeat") else BASE
            require(observations(reply["trace"], trace), f"wrong trace: {key}")
        if key in ("cold", "edit", "repeat", "restore"):
            sv[key] = reply["artifacts"]["sv"]
    require(sv["cold"] and sv["cold"] == sv["restore"] != sv["edit"] == sv["repeat"], "wrong SV replay")


def peak(pid):
    text = Path(f"/proc/{pid}/status").read_text()
    return int(next(row.split()[1] for row in text.splitlines() if row.startswith("VmHWM:")))


def session(compiler, cwd, mode, leaf):
    args, req = requests(mode, leaf)
    data = {key: line(body) for key, body in req.items()}
    costs, raw = {}, {}
    start = perf_counter_ns()
    with subprocess.Popen([compiler, "--session-v1"], cwd=cwd, env=ENV, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
        for key, payload in data.items():
            if key != "cold":
                start = perf_counter_ns()
            process.stdin.write(payload)
            process.stdin.flush()
            answer = process.stdout.readline()
            costs[key] = perf_counter_ns()-start
            require(answer.endswith(b"\n"), f"truncated {key}")
            raw[key] = answer
        costs["rss"] = peak(process.pid)
        process.stdin.close()
        require(process.wait(timeout=10) == 1 and not process.stderr.read() and not process.stdout.read(),
                "expected one failing request")
    check(raw, mode != "plain")
    command = [compiler, "Product.xum", *args, "--sim", "base.jsonl"]
    start = perf_counter_ns()
    with subprocess.Popen(command, cwd=cwd, env=ENV, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
        first = process.stdout.readline()
        costs["first"] = perf_counter_ns()-start
        second = process.stdout.readline()
        third = process.stdout.readline()
        costs["nonzero"] = perf_counter_ns()-start
        raw["cli"] = first + second + third + process.stdout.read()
        require(process.wait(timeout=10) == 0 and not process.stderr.read(), "CLI error")
    require(observations([json.loads(row) for row in raw["cli"].splitlines()], BASE), "wrong interactive output")
    return costs, {k: sha256(v).hexdigest() for k, v in raw.items()}


def prepare_lock(work, compiler, extension):
    manifest = work / "xumi.toml"
    header = 'version=1\ntop="Product"\nsource="Product.xum"\n'
    if extension:
        header += "extensions=" + json.dumps(PACKAGES) + "\n"
    else:
        header += "[libraries]\n" + "".join(f'"{key}"="{path}"\n' for key, path in LIBS.items())
    manifest.write_text(header)
    p = resolve(manifest, compiler=compiler)
    p.lockfile.write_bytes(encoded(p.lock()))
    return manifest


def project(compiler, manifest):
    start = perf_counter_ns()
    p = resolve(manifest, compiler=compiler)
    bound = perf_counter_ns()
    p.verify_lock()
    end = perf_counter_ns()
    lock = p.lock()
    extension = lock.pop("extensions", None)
    require(p.library_paths() == LIBS and len(p.bindings) == 2 and len(p.local_imports) == 4,
            "library graph changed")
    if "extensions=" in manifest.read_text():
        require(set(extension["packages"]) == {"bench.exec", "bench.base"}, "missing packages")
    require(all(item["used"] for item in lock["libraries"].values()), "unused library")
    return dict(resolve=bound-start, verify=end-bound, lock=end-start), {
        "lock_inputs": sha256(encoded([lock, list(p.bindings)])).hexdigest()}
