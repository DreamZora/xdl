"""End-to-end R8 acceptance on extracted binaries. See delivery.md for the independent contract."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import tomllib

from ..evidence_output import new_report, save_report
from ..iteration.standalone import RUNTIME
from ..r8.hardware import runner
from ..stage72 import digest, encode, require

ROOT = Path(__file__).resolve().parents[2] / "examples/r8"
PROJECT = ("project", "system.toml", "--events")
COUNT = 12_485
LATE = 11_386


def pins(index):
    """One-based rows, each UART bit lasts 100 samples, least significant bit first."""
    symbol, _ = divmod(index - 9386, 100)
    frame, bit = divmod(symbol, 10)
    tx = 1
    if 0 <= frame < 3:
        word = (1 << 9) | (b"R8\n"[frame] << 1)
        tx = word >> bit & 1
    high = int(430 <= index <= 461)
    return dict(uart_tx=tx, gpio_o=high, gpio_oe=high, done=int(index >= 9578),
                fault=0, wd_reset=int(258 <= index <= 259))


def inputs(source):
    config = tomllib.loads((ROOT / "system.toml").read_text())
    require(len(config["libs"]) == 16 and config["images"] == {"CODE": "code.hex", "DATA": "data.hex"}
            and config["timing"] == ["board/board.xumt"], "unexpected R8 input set")
    single = [config["source"]]
    for path in config["libs"]:
        single += ["--lib", path]
    for name, path in config["images"].items():
        single += ["--image", f"{name}={path}"]
    single += ["--timing", config["timing"][0]]
    for path in ["system.toml", config["source"], *config["libs"], *config["images"].values(),
                 *config["timing"], "boot.jsonl"]:
        dest = source / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / path, dest)
    return single


def isolate(exe, source, output, static):
    prefix = ["bwrap", "--die-with-parent", "--unshare-all", "--clearenv", "--tmpfs", "/tmp"]
    if not static:
        for name in RUNTIME:
            lib = Path("/lib/x86_64-linux-gnu", name)
            dest = "/lib64" if name.startswith("ld-") else "/lib/x86_64-linux-gnu"
            prefix.extend(["--ro-bind", lib.resolve(strict=True), f"{dest}/{name}"])
    prefix += ["--ro-bind", source.parent, "/src", "--bind", output, "/out",
               "--ro-bind", exe, "/xumi", "--chdir", "/src/r8", "/xumi"]

    def run(*args, data=b"", error=None):
        result = subprocess.run([*prefix, *args], input=data, capture_output=True, timeout=180)
        reason = (args, result.returncode, result.stderr[:1024], result.stdout[:160])
        if error:
            require(result.returncode == 1 and not result.stdout and error.encode() in result.stderr, reason)
            return result.stderr
        require(result.returncode == 0 and not result.stderr, reason)
        return result.stdout
    return run


def verify_trace(run, single, engine):
    trace = run(*single, "--engine", engine, "--events", "boot.jsonl")
    values = trace.splitlines()
    require(len(values) == COUNT + 1, f"unexpected trace length {len(values)}")
    for index, raw in enumerate(values[:-1], 1):
        row = json.loads(raw)
        if row != dict(event=index, after=pins(index)):
            raise ValueError((engine, index, row, pins(index)))
    final = dict(checked=COUNT, engine=engine, events=COUNT, status="ok")
    require(json.loads(values[-1]) == final, "missing completion")
    return len(trace)


def summary(raw):
    report = json.loads(raw)
    for key, value in dict(format="xumi-project-summary-v1", status="passed", top="R8Top",
                           events=COUNT, tests=1, checked=COUNT, after_values=6*COUNT).items():
        require(report.get(key) == value, (key, value, report))
    return report


def sessions(run, plan, good):
    requests = [{"plan": True}, {"summary": True, "events": True}, {"plan": True}]
    data = "".join(json.dumps(dict(version=1, top="system.toml", project=req)) + "\n"
                   for req in requests)
    rows = run("--session-v1", data=data.encode()).splitlines()
    for row, want in zip(rows, [plan, good, plan], strict=True):
        reply = json.loads(row)
        require(reply["ok"] and reply["project"] == want, ("V1 disagrees with CLI", row[:300]))


def deliver(run, single, out, target, identity):
    name = "top." + target
    pair = (*PROJECT, "--summary", "--emit", target, "--map", "-o", "/out/" + name)
    summary(run(*pair))
    rtl = out / name
    actual = rtl.read_bytes()
    require(actual == run(*single, "--emit", target), f"different {target} file")
    sidecar = name + ".map.json"
    info = json.loads((out / sidecar).read_bytes())
    require(info["target"] == target and set(info["outputs"]) == {target}
            and info["outputs"][target]["sha256"] == digest(actual), "wrong sidecar target or bytes")
    verify = (*PROJECT, "--verify-map", "/out/" + sidecar, "--verify-" + target, "/out/" + name)
    verified = json.loads(run(*verify))
    require(verified["ok"] and verified["verified"] == ["map", target], verified)
    rtl.write_bytes(actual + b"\n")
    run(*verify, error="E_STALE_RTL")
    rtl.write_bytes(actual)
    require(json.loads(run(*verify)) == verified, "RTL verification failed after recovery")

    directory = "kit-" + target
    cmd = ("export", "system.toml", "--events", "--format", target, "--out", "/out/" + directory)
    manifest = json.loads(run(*cmd))
    kit = out / directory
    require(manifest == json.loads((kit / "manifest.json").read_bytes())
            and manifest["project"]["identity"] == identity, "exported another configuration")
    require(json.loads(run(*cmd, "--check")) == manifest, "export check changed the manifest")
    require((kit / ("design." + target)).read_bytes() == actual, "delivery and export differ")
    return json.loads((kit / "map.json").read_bytes())


def reject_and_recover(run, src, out, good):
    path = src / "boot.jsonl"
    original = path.read_bytes()
    rows = original.splitlines(keepends=True)
    bad = json.loads(rows[LATE - 1])
    bad["expect"]["uart_tx"] = 1
    path.write_bytes(b"".join(rows[:LATE-1]) + json.dumps(bad).encode() + b"\n{\n")
    cmd = (*PROJECT, "--summary", "--emit", "sv", "--map", "-o", "/out/retry.sv")
    error = json.loads(run(*cmd, error="E_MISMATCH"))
    diag = error["diagnostic"]
    for key, value in dict(index=LATE, phase="after", signal="uart_tx", actual=0, expected=1).items():
        require(diag["event"][key] == value, diag)
    require(diag["secondary"]["line"] == LATE and not list(out.glob("retry.sv*")), error)
    rows[-1] = json.dumps(dict(inputs=json.loads(rows[-1])["inputs"])).encode() + b"\n"
    path.write_bytes(b"".join(rows))
    run(*PROJECT, "--summary", error="E_TRACE")
    path.write_bytes(original)
    require(summary(run(*PROJECT, "--summary")) == good, "incomplete recovery")
    summary(run(*cmd))
    for suffix in ["", ".map.json"]:
        require((out / ("retry.sv" + suffix)).read_bytes() == (out / ("top.sv" + suffix)).read_bytes(),
                "recovered output changed")
    return diag


def external(run, out, definitions):
    """Use the pre-existing independent pin testbench, on these exact project files."""
    graph = {k: {n: item["definition"] for n, item in d["instances"].items()}
             for k, d in definitions.items()}
    require("machine" in graph["R8Top"] and "transmitter" in graph["R8Top"], "missing SoC")
    for target, dest in runner.FILES.items():
        if target in ("sv", "v"):
            shutil.copyfile(out / ("top." + target), out / dest)
        else:
            (out / dest).write_bytes(run(*PROJECT, "--emit", target))

    def exercise(target):
        result = runner.synthesize(out, graph, target)
        for phase in ("raw", "mapped"):
            trace, observed, _ = runner.play(out, target, phase)
            require(observed["observations"] == 24_001, "truncated hardware trace")
            for index, bits in enumerate(trace.splitlines()[:COUNT], 1):
                expected = pins(index)
                wanted = "".join(str(expected[name]) for name in runner.OUTPUTS)
                if bits != wanted:
                    raise ValueError((target, phase, index, bits, wanted))
            result[phase] = observed
        return target, result

    with ThreadPoolExecutor(max_workers=2) as pool:
        data = dict(pool.map(exercise, runner.FILES))
    require(len({v[phase]["trace_sha256"] for v in data.values() for phase in ("raw", "mapped")}) == 1,
            "external pin histories disagree")
    return data


def verify(exe, root, static, hardware):
    src = root / "input/r8"
    src.mkdir(parents=True)
    single = inputs(src)
    out = root / "output"
    out.mkdir()
    run = isolate(exe, src, out, static)
    plan = json.loads(run("project", "system.toml", "--plan"))
    require(plan["status"] == "not_run" and plan["format"] == "xumi-project-plan-v1", "plan ran tests")
    engine = "orc" if static else "interpreter"
    size = verify_trace(run, single, engine)
    report = json.loads(run(*PROJECT))
    end = dict(engine="interpreter", status="ok", events=COUNT, checked=COUNT)
    expected = [dict(event=i, after=pins(i)) for i in range(1, COUNT+1)]
    expected_digest = digest(encode([*expected, end]))
    require(report["units"][report["unit"]]["traces"]["boot"] == dict(end, sha256=expected_digest),
            "legacy canonical trace digest changed")
    receipt = run(*PROJECT, "--summary")
    require(len(receipt) <= 1024, "summary exceeds 1 KiB")
    good = summary(receipt)
    sessions(run, plan, good)
    dual = json.loads(run(*single, "--emit", "map"))
    require(len(dual["sources"]) == 17 and set(dual["images"]) == {"CODE", "DATA"}
            and [r["file"] for r in dual["timing_files"]] == ["board/board.xumt"], "missing inputs")
    for target in ("sv", "v"):
        require(deliver(run, single, out, target, plan["identity"]) == dual,
                f"{target} export changed dual map")
    failure = reject_and_recover(run, src, out, good)
    timing = src / "board/board.xumt"
    initial = timing.read_text()
    timing.write_text(initial.replace("40ns", "41ns"))
    run(*PROJECT, "--verify-map", "/out/top.sv.map.json", error="E_STALE_MAP")
    require(run(*PROJECT, "--emit", "sv") == (out / "top.sv").read_bytes(), "timing changed RTL")
    timing.write_text(initial)
    run(*PROJECT, "--verify-map", "/out/top.sv.map.json", "--verify-sv", "/out/top.sv")
    result = dict(revision=os.environ["GITHUB_SHA"], tools=runner.tools(exe), raw_engine=engine,
                  full_bytes=size, receipt_bytes=len(receipt), receipt=good, project_trace=expected_digest,
                  late_error=failure, recovered=True, plan_identity=plan["identity"])
    if hardware:
        result["hardware"] = external(run, out, dual["definitions"])
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--out", type=new_report, required=True)
    parser.add_argument("--static-orc", action="store_true")
    parser.add_argument("--hardware", action="store_true")
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        report = verify(args.compiler.resolve(strict=True), Path(tmp), args.static_orc, args.hardware)
    save_report(args.out, json.dumps(report, indent=2) + "\n")
    print("R8:", report["receipt"], "late event", report["late_error"]["event"]["index"])
