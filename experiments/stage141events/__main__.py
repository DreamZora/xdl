"""Isolated explicit-event JIT replay; Python drives only the host and the oracle."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from ..example_history import ROOT as HISTORY
from .oracle import meter

HERE = Path(__file__).resolve().parent
ENGINES = ("interpreter", "orc")
COUNT = 4096


def require(ok, detail):
    if not ok:
        raise ValueError(detail)


def sandbox(exe, directory):
    # ldd is applied only to the explicitly supplied, trusted compiler.
    result = subprocess.run(["ldd", exe], text=True, capture_output=True, env=os.environ | {"LC_ALL": "C"})
    report = result.stdout + result.stderr
    require("not found" not in report and "python" not in report.lower(), report)
    libs = sorted(set(re.findall(r"(/\S+) \(0x", report)))
    if not libs:
        headers = subprocess.check_output(["readelf", "-Wd", "-l", exe], text=True)
        require("INTERP" not in headers and "(NEEDED)" not in headers, report)
    cmd = ["bwrap", "--die-with-parent", "--unshare-all", "--clearenv"]
    for name in libs:
        cmd += ["--ro-bind", str(Path(name).resolve(strict=True)), name]
    return cmd + ["--ro-bind", str(exe), "/xumi", "--ro-bind", str(directory), "/case",
                  "--chdir", "/case", "/xumi"]


def pe(size):
    # Signed integers with full multiplication, not the DUT's shift/add circuit.
    def signed(x):
        return x - 256 if x >= 128 else x

    a = weight = total = 0
    prev = 0
    for i in range(size):
        inputs = dict(clk=i % 2, rst_n=int(i % 313 not in (0, 1)), load_weight=int(i % 5 != 1),
                      weight_in=(i * 47 + 121) % 256, act_in=(i * 19 + 57) % 256,
                      psum_in=(i * 1013904223 + 0xfffffffe) % (1 << 32))
        if not inputs["rst_n"]:
            a = weight = total = 0
        elif inputs["clk"] and not prev:
            a = inputs["act_in"]
            total = (inputs["psum_in"] + signed(a) * signed(weight)) % (1 << 32)
            if inputs["load_weight"]:
                weight = inputs["weight_in"]
        prev = inputs["clk"]
        yield dict(inputs=inputs, expect=dict(act_out=a, dbg_weight=weight, psum_out=total))


def expected(rows, engine, *, known=False, probes=()):
    records = []
    for i, row in enumerate(rows, 1):
        out = row["expect"]
        if probes:
            out = out | probes[i-1]
        if known:
            masks = dict(issued=0 if i == 1 else 31, tail=28 if i == 1 else 31, parity=1, measured=15)
            out = {key: dict(value=value or 0, known=masks[key]) for key, value in out.items()}
        records.append(dict(event=i, after=out))
    return records + [dict(engine=engine, status="ok", events=len(rows), checked=len(rows))]


def encode(rows):
    return b"".join(json.dumps(row, separators=(",", ":")).encode() + b"\n" for row in rows)


def invoke(cmd, code=0, error=None):
    p = subprocess.run(cmd, capture_output=True, timeout=60)
    require(p.returncode == code and
            (error in p.stderr if error else not p.stderr), (cmd[-9:], p.returncode, p.stderr[:512]))
    return p.stdout


def audit(project, exe, prefix, rows, probes):
    def dump(name, content):
        (project / name).write_bytes(content)

    original = (project / "meter.xum").read_text()
    dump("input", encode(dict(inputs=row["inputs"]) for row in rows))
    dump("bad", encode(rows[:1024] + [rows[1024] | {"expect": rows[1024]["expect"] | {"issued": 10}}]) + b"{\n")
    dump("probes", encode(row | {"expect": row["expect"] | pins} for row, pins in zip(rows, probes)))
    for engine in ENGINES:
        cmd = [*prefix, "meter.xum", "--engine", engine, "--events"]
        raw = invoke([*cmd, "meter", "--known-bits"])
        require(list(map(json.loads, raw.splitlines())) == expected(rows, engine, known=True), "mask")
        raw = invoke([*cmd, "probes", "--probe", "meter.phase", "--probe", "meter.history"])
        require(list(map(json.loads, raw.splitlines())) == expected(rows, engine, probes=probes), "probe")
        err = b"E_MISMATCH: event 1025 signal=issued expected=10 actual=11"
        raw = invoke([*cmd, "bad", "--batch-size", "257"], 1, err)
        require(list(map(json.loads, raw.splitlines())) == expected(rows, engine)[:1024], "prefix")

        for old, new, row, name, phase in [
            ("issue ? count +% 1 : count", "count +% 1", 36, "held", "before"),
            ("next history = level", "next history = !level", 10, "lag", "after"),
        ]:
            (project / "meter.xum").write_text(original.replace(old, new))
            result = json.loads(invoke([*cmd, "input", "--verify"], 1))
            first = result["first"]
            require((result["engine"], result["mode"], first["row"], first["name"], first["phase"])
                    == (engine, "events", row, name, phase), first)
        (project / "meter.xum").write_text(original)
        good = json.loads(invoke([*cmd, "input", "--verify"]))
        require(good["engine"] == engine and good["first"] is None
                and {r["name"]: r["hits"] for r in good["rules"]}
                == {"held": 436, "lag": 569, "sampled": 269}, good)

        req = dict(version=1, top="meter.xum", events="meter", engine=engine)
        data = encode([req, req | {"events": "bad", "capture": True}, req])
        proc = subprocess.run([*prefix, "--session-v1"], input=data, capture_output=True, timeout=60)
        require(proc.returncode == 1 and not proc.stderr, proc.stderr[:512])
        first, fail, restored = map(json.loads, proc.stdout.splitlines())
        trace = expected(rows, engine)
        require(first["trace"] == restored["trace"] == trace and not first["plan_reused"]
                and restored["plan_reused"] and fail["trace"] == trace[:1024], "session replay")
        diag = fail["diagnostic"]
        require(diag["code"] == "E_MISMATCH" and diag["event"] == dict(
            index=1025, kind="event", signal="issued", inputs=rows[1024]["inputs"],
            expected=10, actual=11, phase="after"), diag)
        with tempfile.TemporaryDirectory() as empty:
            root = Path(empty)
            (root / "bundle").write_text(json.dumps(fail["bundle"]))
            replay = json.loads(invoke([*sandbox(exe, root), "--replay-bundle", "bundle"]))
            require(replay["reproduced"] and replay["diagnostic"] == diag, replay.get("diagnostic"))


def check(prefix, name, libs, rows):
    expected_trace = {k: expected(rows, k) for k in ENGINES}
    top = name + ".xum"
    args = [*prefix, top, "--events", name, "--batch-size", "257"]
    for path in libs:
        args += ["--lib", path]
    for engine in ENGINES:
        raw = invoke([*args, "--engine", engine])
        require(list(map(json.loads, raw.splitlines())) == expected_trace[engine], (name, "CLI"))
        request = dict(version=1, top=top, events=name, libs=libs, engine=engine)
        proc = subprocess.run([*prefix, "--session-v1"], input=encode([request]*2),
                              capture_output=True, timeout=60, check=True)
        require(not proc.stderr, proc.stderr[:512])
        first, hot = map(json.loads, proc.stdout.splitlines())
        for hit, result in enumerate((first, hot)):
            require(result["ok"] and result["trace"] == expected_trace[engine]
                    and result["plan_reused"] == bool(hit), (name, "V1"))
        print(name, expected_trace[engine][-1])


def prepare(project):
    rows, probes, counts = meter(COUNT)
    for src in [HERE / "meter.xum", HISTORY / "examples/tiny_tpu/Pe.xum", HISTORY / "examples/mac/Mul8.xum"]:
        shutil.copyfile(src, project / src.name)
    cases = {"meter": (rows, []), "Pe": (list(pe(COUNT)), ["Mul8.xum"])}
    for name, (trace, _) in cases.items():
        (project / name).write_bytes(encode(trace))
    return cases, probes, counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    exe = parser.parse_args().compiler.resolve(strict=True)
    with tempfile.TemporaryDirectory() as tmp:
        project = Path(tmp)
        prefix = sandbox(exe, project)
        cases, probes, counts = prepare(project)
        print(dict(counts))
        audit(project, exe, prefix, cases["meter"][0], probes)
        for name, (trace, libs) in cases.items():
            check(prefix, name, libs, trace)


if __name__ == "__main__":
    main()
