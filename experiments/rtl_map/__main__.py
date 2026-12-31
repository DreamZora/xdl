"""Replay a shared definition, mapping faults and a six-module CPU."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from subprocess import PIPE, Popen, run
from tempfile import TemporaryDirectory

from ..syntax.verify_rtl import ROOT, write_dut
from . import audit, behavior, lowering
from .audit import require

BOTH = ("sv", "v")
EMIT = ["map", "sv", "v", "ir", "timing"]
TRACE = dict(version=1, top="TraceTop.xum", libs=["TraceLane.xum"],
             timing=["board.xumt", "right.xumt"], emit=EMIT)
CORE = dict(version=1, top="Core32.xum", emit=EMIT, timing=[],
            libs=[f"{name}.xum" for name in ("Alu32", "Decode32", "Imm32", "Lane32", "RegFile")])


def args(request):
    argv = [request["top"]]
    for key, opt in (("libs", "--lib"), ("timing", "--timing")):
        for path in request[key]:
            argv.extend([opt, path])
    for key, value in request.get("params", {}).items():
        argv.extend(["-P", f"{key}={value}"])
    if request.get("no_source_comments"):
        argv.append("--no-source-comments")
    return argv


def invoke(folder, compiler, request, *options, error=None):
    p = run([compiler, *args(request), *options], cwd=folder, capture_output=True,
            text=True, timeout=30)
    if error:
        require(p.returncode == 1 and not p.stdout and error in p.stderr,
                f"expected {error} from {options}, got {p.returncode} {p.stderr}")
        return p.stderr.strip()
    require(p.returncode == 0 and not p.stderr, f"{options}: {p.stderr}")
    return p.stdout


def exports(folder, compiler, request):
    outputs = {}
    for target in request["emit"]:
        opts = request if target in ("map", *BOTH) else dict(request, no_source_comments=False)
        raw = invoke(folder, compiler, opts, "--emit", target)
        outputs[target] = raw if target in BOTH else json.loads(raw)
    return outputs


def check_files(folder, compiler, req, artifacts):
    for key in ("map", *BOTH):
        (folder / key).write_text(artifacts[key] if key in BOTH else json.dumps(artifacts[key]))
    opts = ("--verify-map", "map", "--verify-sv", "sv", "--verify-v", "v")
    receipt = json.loads(invoke(folder, compiler, req, *opts))
    require(receipt == dict(ok=True, top=artifacts["map"]["top"], verified=["map", "sv", "v"]),
            "incomplete file verification")


def trace(folder, compiler, server):
    original = {p.name: p.read_text() for p in (ROOT / "examples/mapping").glob("*.xum*")}
    rows = []
    baseline, evidence = {}, {}
    for name in ("original", "plain", "shift_plain", "shift", "unshift", "step", "swap", "restore",
                 "budget", "final"):
        files = original.copy()
        plain = name in ("plain", "shift_plain")
        step = 2 if name == "step" else 1
        if name.startswith("shift"):
            files["TraceLane.xum"] = "// moved\n" + files["TraceLane.xum"]
        if name == "swap":
            files["TraceTop.xum"] = files["TraceTop.xum"].replace(
                "drive a = left.value", "drive a = right.value").replace(
                "drive b = right.value", "drive b = left.value")
        if name == "budget":
            files["board.xumt"] = files["board.xumt"].replace("1.1ns", "1.2ns")
        for path, text in files.items():
            (folder / path).write_text(text)
        req = dict(TRACE, params={"RIGHT_STEP": step}, no_source_comments=plain)
        server.stdin.write(json.dumps(req) + "\n")
        server.stdin.flush()
        reply = json.loads(server.stdout.readline())
        require(reply["ok"], reply.get("error"))
        hot = reply["artifacts"]
        cold = exports(folder, compiler, req)
        for key in EMIT:
            require(hot[key] == cold[key], f"{name} {key} hot vs cold")
        mapping = hot["map"]
        audit.trace(mapping, step, name == "swap", name == "budget")
        row = dict(edit=name, locations=audit.audit(folder, cold), rebuilt=reply["rebuilt"],
                   reused=reply["reused"], rebound=reply["timing_rebound"])
        outputs = {k: cold[k] for k in BOTH}
        if name in ("original", "plain"):
            check_files(folder, compiler, req, cold)
            baseline[plain] = cold
            (folder / f"base{int(plain)}").write_text(json.dumps(mapping))
            evidence[name] = [lowering.inspect(outputs[k], k, mapping) for k in BOTH]
        base = baseline[plain]
        if name in ("original", "plain", "step", "swap"):
            row["behavior"] = behavior.check(compiler, folder, step, outputs, swapped=name == "swap")
        if name in ("unshift", "restore", "final"):
            require(cold == base, f"{name}: failed to restore snapshot")
            check_files(folder, compiler, req, cold)
        if name in ("shift_plain", "budget"):
            require(all(cold[k] == base[k] for k in BOTH), f"unexpected RTL change: {name}")
        if name.startswith("shift"):
            lane = mapping["definitions"][lowering.LANE]
            require(lane["signals"]["count"]["source"]["line"] == 7, "shifted count")
        if name == "budget":
            require(not row["rebuilt"] and row["rebound"], "budget did not reuse hardware")
        if name == "step":
            require(lowering.LANE in row["reused"] and "TraceLane$STEP$2" in row["rebuilt"],
                    "shared leaf invalidation")
        if name not in ("original", "plain", "unshift", "restore", "final"):
            msg = invoke(folder, compiler, req, "--verify-map", f"base{int(plain)}",
                         error="E_STALE_MAP")
            row["rejected"] = msg
            if name == "swap":
                for target, rtl in outputs.items():
                    try:
                        lowering.inspect(rtl, target, mapping)
                    except ValueError as exc:
                        require("TraceTop.left.value -> a" in str(exc), str(exc))
                    else:
                        raise ValueError(f"{target}: swapped netlist accepted")
                require(all(marker in msg for marker in ("TraceTop.xum:9:", "TraceTop.a",
                                                         "left.value", "right.value")), msg)
            if name == "budget":
                require("timing_files" in msg and "board.xumt" in msg, msg)
            if name.startswith("shift"):
                require("TraceLane.xum" in msg, msg)
            if name == "step":
                require("RIGHT_STEP" in msg and "saved 1, current 2" in msg, msg)
            if name in ("shift", "step"):
                # Keep the new map but pair it with the older generated text.
                (folder / "current").write_text(json.dumps(mapping))
                for target in BOTH:
                    (folder / target).write_text(base[target])
                    invoke(folder, compiler, req, "--verify-map", "current",
                           f"--verify-{target}", target, error="E_STALE_RTL")
        rows.append(row)
    return dict(edits=rows, lowering=evidence)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, required=True)
    cli.add_argument("--json", type=Path)
    options = cli.parse_args()
    compiler = options.compiler.resolve(strict=True)
    digest = sha256(compiler.read_bytes()).hexdigest()
    with TemporaryDirectory() as tmp:
        folder = Path(tmp)
        with Popen([compiler, "--session-v1"], cwd=folder, text=True,
                   stdin=PIPE, stdout=PIPE) as server:
            report = trace(folder, compiler, server)
            server.stdin.close()
            require(server.wait(timeout=10) == 0 and not server.stdout.read(), "session exit")
        report["core"] = []
        work = folder / "cpu"
        work.mkdir()
        for source in (CORE["top"], *CORE["libs"]):
            (work / source).write_bytes((ROOT / "examples/rv32" / source).read_bytes())
        for plain in (False, True):
            req = dict(CORE, no_source_comments=plain)
            artifacts = exports(work, compiler, req)
            audit.core(artifacts["map"])
            totals = audit.audit(work, artifacts)
            for target in BOTH:
                write_dut(folder, artifacts[target], target)
            check_files(work, compiler, req, artifacts)
            report["core"].append(dict(comments=not plain, locations=totals,
                                       outputs=artifacts["map"]["outputs"]))
    require(digest == sha256(compiler.read_bytes()).hexdigest(), "compiler changed")
    report.update(compiler_sha256=digest,
                  yosys=run(["yosys", "-V"], check=True, capture_output=True, text=True).stdout.strip())
    if options.json:
        options.json.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print("TraceTop", len(report["edits"]), "hot/cold builds, 4 behavior and 4 Yosys checks")
    print("Core32 locations", [row["locations"] for row in report["core"]])


if __name__ == "__main__":
    main()
