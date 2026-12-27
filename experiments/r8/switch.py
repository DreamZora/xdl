"""Replay the checked pin traces after cache configuration changes in one process."""
from collections import Counter
from hashlib import sha256
import json
import shutil
from subprocess import PIPE, Popen, run

from ..stage5.runner import edit


def engines(compiler, jit, work, args):
    rejected = {}
    for binary, engine in [(compiler, "interpreter"), (jit, "orc")]:
        if binary is None:
            continue
        proc = run([binary, *args, "--sim", "-", "--engine", engine], input="",
                   cwd=work, capture_output=True, text=True, timeout=20)
        if not proc.returncode or proc.stdout or "E_TARGET" not in proc.stderr:
            raise ValueError(f"{engine}: expected an unsupported target, got {proc.stderr}")
        rejected[engine] = proc.stderr.strip()
    return rejected


def replay(compiler, work, cases):
    work.mkdir()
    (work / "board.xdlt").write_text("timing for R8Top { clock sys_clk = 40ns clock io_clk = 80ns }\n")
    reports, fingerprints = [], {}
    with Popen([compiler, "--session-v1"], cwd=work, text=True, stdin=PIPE, stdout=PIPE) as proc:
        def issue(request):
            proc.stdin.write(json.dumps(request) + "\n")
            proc.stdin.flush()
            return json.loads(proc.stdout.readline())

        try:
            for mode, damaged in [("handoff", False), ("handoff", False), ("off", False),
                                  ("handoff", False), ("handoff", True), ("handoff", False)]:
                source = cases[mode]
                project = json.loads((source / "project.json").read_bytes())
                for name in project["sources"]:
                    shutil.copyfile(source / name, work / name)
                for image in project["images"].values():
                    shutil.copyfile(source / image["path"], work / image["path"])
                request = dict(version=1, top="R8Top.xdl", libs=[f+".xdl" for f in project["libraries"]],
                               images={k: v["path"] for k, v in project["images"].items()},
                               timing=["board.xdlt"], events="events.jsonl", emit=["timing", "ir"])
                if damaged:
                    top = work / "R8Top.xdl"
                    top.write_text(edit(top.read_text(), "tx_ready = bytes.ready", "tx_ready = bytes.valid"))
                    answer = issue(request)
                    if answer["ok"] or answer["diagnostic"]["code"] != "E_CDC":
                        raise ValueError("wrong domain on FIFO feedback was accepted")
                    reports.append(dict(mode=mode, rejected="E_CDC", at=answer["diagnostic"]["primary"]))
                    continue
                shutil.copyfile(source / "events.jsonl", work / "events.jsonl")
                answer = issue(request)
                if not answer["ok"]:
                    raise ValueError(answer["diagnostic"])
                trace = answer.pop("trace")
                expected = dict(status="ok", engine="interpreter", checked=24257, events=24257)
                if trace[-1] != expected or len(trace) != expected["events"]+1:
                    raise ValueError(f"unexpected replay summary: {trace[-1]}")
                del trace
                timing = answer["artifacts"]["timing"]
                clocks = {c["port"]: c["period_ns"] for c in timing["clocks"]}
                sinks = Counter(c["root_port"] for c in timing["clock_bindings"])
                if (clocks != {"sys_clk":"40", "io_clk":"80"} or
                        sinks != dict(sys_clk=15 if mode == "handoff" else 10, io_clk=2)):
                    raise ValueError(f"unexpected clocks or pin counts {clocks} {sinks}")
                for binding in timing["clock_bindings"]:
                    root = "io_clk" if binding["instance"].startswith("R8Top.transmitter") else "sys_clk"
                    if binding["root_port"] != root:
                        raise ValueError(f"misbound clock at {binding['instance']}")
                digest = sha256(json.dumps(answer["artifacts"], sort_keys=True).encode()).hexdigest()
                if fingerprints.setdefault(mode, digest) != digest:
                    raise ValueError("warm IR or timing is stale")
                hit = bool(reports and reports[-1]["mode"] == mode)
                if answer["plan_reused"] != hit or bool(answer["rebuilt"]) == hit:
                    raise ValueError("wrong plan invalidation or failed-edit rollback")
                reports.append(dict(mode=mode, hit=hit, rebuilt=answer["rebuilt"],
                                    reused=answer["reused"], sinks=dict(sinks),
                                    ir_timing_sha256=digest, checked=expected["checked"]))
        finally:
            proc.stdin.close()
            proc.wait(timeout=20)
        # One deliberate invalid edit makes the session exit nonzero after all replies.
        if proc.returncode != 1:
            raise ValueError(f"expected failed-edit exit code 1, got {proc.returncode}")
    return reports
