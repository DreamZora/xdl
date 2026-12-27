"""Alternate clean and warm builds across a real leaf edit, including rollback."""
from hashlib import sha256
import json
import shutil

from ..stage7d.edits import launch, finish
from ..stage33b.__main__ import run, digest
from . import HERE, QUERY, require
from .oracle import image, trace

FORMATS = ("sv", "v", "rtlil")
BUILDS = ("default", "rtl", "word")


def encoded(rows):
    return "".join(json.dumps(r, sort_keys=True, separators=(",", ":"))+"\n" for r in rows)


def fault(design, original, changed):
    for n, (a, b) in enumerate(zip(original, changed, strict=True), 1):
        for phase in ("before", "expect"):
            if phase not in a:
                continue
            for key in design.outputs:
                if a[phase][key] != b[phase][key]:
                    return dict(sample=n, phase="after" if phase == "expect" else phase, signal=key,
                                expected=a[phase][key], actual=b[phase][key])
    raise ValueError("ineffective read_old edit")


def verify_snapshot(work, args, design, old, artifacts):
    top, leaf = design.top, design.leaf
    run(work, *args, "--emit", "netmap", "-o", "map.json")
    meta = json.loads((work/"map.json").read_bytes())
    sources = {k+".xdl": digest(work/f"{k}.xdl") for k in (top, leaf)}
    memory = meta["definitions"][leaf]["memories"]["cells"]
    require(meta["paths"] == {top: top, top+".bank": leaf} and meta["sources"] == sources and
            meta["images"] == {"DATA": digest(work/"data.hex")} and memory["image"] == "DATA" and
            memory["read"]["mode"] == ("read_old" if old else "read_new"), "wrong map or paths")
    verify = ["--verify-map", "map.json"]
    for fmt in FORMATS:
        name = "source."+fmt
        run(work, *args, "--emit", fmt, "-o", name)
        require((work/name).read_text() == artifacts[fmt] and
                meta["outputs"][fmt]["sha256"] == digest(work/name), "stale output")
        verify.extend(["--verify-"+fmt, name])
    result = json.loads(run(work, *args, *verify))
    require(result["ok"] and set(result["verified"]) == {"map", *FORMATS}, "verification coverage")
    return digest(work/"map.json")


def exercise(work, design, exe, traces, first, unique):
    work.mkdir()
    top, leaf = design.top+".xdl", design.leaf+".xdl"
    shutil.copyfile(HERE/top, work/top)
    source = (HERE/leaf).read_text()
    require(source.count("read_new(") == 1, "ambiguous edit")
    (work/"data.hex").write_text("".join(f"{x:x}\n" for x in image(design)))
    args = [exe, top, "--lib", leaf, "--image", "DATA=data.hex"]
    request = json.dumps(dict(version=1, top=top, libs=[leaf], images=dict(DATA="data.hex"),
                              sim="rows.jsonl", emit=[*FORMATS, "ir"], engine="interpreter"))+"\n"
    session = [exe, "--session-v1"]
    warm = launch(work, session)
    records = []
    try:
        for step, old in (("start", False), ("repeat", False), ("fault", True), ("restore", False)):
            (work/leaf).write_text(source.replace("read_new(", "read_old(") if old else source)
            rows = traces[old]
            (work/"rows.jsonl").write_text(encoded(rows))
            replies = {}
            for mode in (("warm", "clean") if old or step == "start" else ("clean", "warm")):
                process = warm if mode == "warm" else launch(work, session)
                process.stdin.write(request.encode())
                process.stdin.flush()
                response = json.loads(process.stdout.readline())
                if mode == "clean":
                    finish(process, 0)
                reuse = mode == "warm" and step == "repeat"
                keys = {design.top, design.leaf}
                require(response["ok"] and response["top"] == design.top and
                        set(response["rebuilt"]) == (set() if reuse else keys) and
                        set(response["reused"]) == (keys if reuse else set()) and
                        response["plan_reused"] == reuse, f"{design.top} {mode} {step}: cache")
                samples = response["trace"]
                require(samples.pop() == dict(status="ok", samples=len(rows), checked=len(rows),
                                              engine="interpreter"), "short interpreter trace")
                for i, (sample, row) in enumerate(zip(samples, rows, strict=True), 1):
                    require(sample == dict(before=row.get("before"), after=row["expect"], sample=i),
                            f"{design.top} {step} interpreter {i}")
                replies[mode] = response["artifacts"]
            require(replies["warm"] == replies["clean"], f"{step}: different warm artifacts")
            artifacts = replies["clean"]
            mapping = verify_snapshot(work, args, design, old, artifacts)
            hashes = {}
            for fmt, text in artifacts.items():
                data = text if fmt in FORMATS else json.dumps(text, sort_keys=True)
                key = sha256(data.encode()).hexdigest()
                hashes[fmt] = key
                if fmt in FORMATS:
                    unique.setdefault((old, fmt, key), text)
            record = dict(hashes=hashes, map=mapping, stimulus=digest(work/"rows.jsonl"))
            if step == "start":
                shutil.copyfile(work/"map.json", work/"initial.json")
            elif old:
                require(all(hashes[k] != records[0]["hashes"][k] for k in hashes), "edit not observed")
                run(work, *args, "--verify-map", "initial.json", status=1, log="stale.log")
                require("E_STALE_MAP:" in (work/"stale.log").read_text(), "stale map accepted")
                (work/"original.jsonl").write_text(encoded(traces[False]))
                run(work, *args, "--sim", "original.jsonl", status=1, log="fault.log")
                message = (work/"fault.log").read_text()
                want = "E_MISMATCH: sample {sample} phase={phase} signal={signal}".format(**first)
                require(want in message and "expected={expected} actual={actual}".format(**first) in message,
                        message[:400])
            else:
                require(record == records[0], f"{step} did not match original")
            records.append(record)
    finally:
        finish(warm, 0)
    return dict(new=records[0], old=records[2], repeated=True, restored=True, stale="E_STALE_MAP")


def snapshots(work, design, builds):
    work.mkdir()
    rows, counts = trace(design)
    mutated, _ = trace(design, True)
    first = fault(design, rows, mutated)
    traces = {False: rows, True: mutated}
    unique = {}
    reports = {k: exercise(work/k, design, exe, traces, first, unique) for k, exe in builds.items()}
    for build, changed in (("word", {"rtlil"}), ("rtl", {"sv", "v"} if design == QUERY else set())):
        original, trial = reports["default"], reports[build]
        a, b = (r["new"]["hashes"] for r in (original, trial))
        require({k for k in a if a[k] != b[k]} == changed, f"{build} wrong scope")
        require(original["old"] == trial["old"], "read_old changed between builds")
    return dict(counts=counts, cycles=len(rows), first=first, builds=reports,
                image=digest(work/"default/data.hex")), unique, traces
