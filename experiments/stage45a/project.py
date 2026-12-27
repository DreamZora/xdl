"""Test explicit and typed sources in the same project, including rollback."""
import json

from ..stage7d.edits import launch, finish
from ..stage33b.__main__ import run, digest
from ..stage39c.project import encoded
from . import HERE, FORMATS, sources, require


def summary(ir, hold):
    definitions = ir["definitions"]
    regs, nodes = 0, 0
    expected = {"DualFilter"} | {f"Qualifier$HOLD${h}" for h in (hold, hold+1)}
    require(set(definitions) == expected, "wrong specializations")
    for name, definition in definitions.items():
        nodes += len(definition["nodes"])
        signals = definition["signals"]
        if name != "DualFilter":
            width = int(name.split("$")[-1]).bit_length()
            limit = signals["limit"]
            require(limit["width"] == width and limit["role"] == "wire", "wrong local width or state")
        regs += sum(s["width"] for s in signals.values() if s["role"] == "register")
    require(regs == 4 + hold.bit_length() + (hold+1).bit_length(), "additional register")
    return dict(nodes=nodes, state=regs)


def verify_sim(lines, rows, engine):
    require(lines.pop() == dict(status="ok", engine=engine, checked=len(rows), samples=len(rows)),
            "wrong engine or incomplete trace")
    for i, (line, row) in enumerate(zip(lines, rows, strict=True), 1):
        require(line == dict(sample=i, after=row["expect"], before=row.get("before")),
                f"{engine}: observation {i}")


def clean(work, args, source, rows, hold):
    (work/"Qualifier.xdl").write_text(source)
    result = run(work, *args, "--sim", "rows.jsonl", "--batch-size", "37")
    verify_sim(list(map(json.loads, result.splitlines())), rows, "interpreter")
    artifacts = {fmt: run(work, *args, "--emit", fmt) for fmt in FORMATS}
    artifacts["ir"] = json.loads(run(work, *args, "--emit", "ir"))
    run(work, *args, "--emit", "netmap", "-o", "map.json")
    verify = ["--verify-map", "map.json"]
    for fmt in FORMATS:
        (work/f"out.{fmt}").write_text(artifacts[fmt])
        verify.extend(["--verify-"+fmt, f"out.{fmt}"])
    reply = json.loads(run(work, *args, *verify))
    require(reply["ok"] and set(reply["verified"]) == {"map", *FORMATS}, "file verification")
    info = summary(artifacts["ir"], hold)
    info.update(map=digest(work/"map.json"), bytes=len(source.encode()),
                lines=len(source.splitlines()), source=digest(work/"Qualifier.xdl"))
    return artifacts, info


def inject(work, args, source, hold, engine):
    for old, new, sample, want in (
        ("HOLD : LOW", "LOW : LOW", hold, 0),
        (">= limit", "> limit", 2*hold+3, 1),
    ):
        require(source.count(old) == 1, "ambiguous edit")
        (work/"Qualifier.xdl").write_text(source.replace(old, new))
        run(work, *args, "--sim", "rows.jsonl", "--engine", engine, "--batch-size", "37",
            status=1, log="fault.log")
        message = (work/"fault.log").read_text()
        require(f"E_MISMATCH: sample {sample} phase=after signal=a expected={want} actual={1-want}"
                in message, message[:400])
    (work/"Qualifier.xdl").write_text(source)


def project(work, builds, hold, rows):
    work.mkdir()
    plain, typed, jit = builds
    regular, marked = sources()
    (work/"DualFilter.xdl").write_text((HERE/"DualFilter.xdl").read_text())
    (work/"rows.jsonl").write_text(encoded(rows))
    args = ("DualFilter.xdl", "--lib", "Qualifier.xdl", "-P", f"HOLD={hold}")
    results = dict(samples=len(rows), vectors=digest(work/"rows.jsonl"),
                   first_after_a=dict(early=hold, late=2*hold+3))
    snapshots = {}
    for mode, exe, source in (("ordinary", plain, regular), ("compatible", typed, regular),
                              ("typed", typed, marked)):
        artifacts, info = clean(work, (exe, *args), source, rows, hold)
        inject(work, (exe, *args), source, hold, "interpreter")
        result = run(work, jit, *args, "--sim", "rows.jsonl", "--engine", "orc")
        verify_sim(list(map(json.loads, result.splitlines())), rows, "orc")
        inject(work, (jit, *args), source, hold, "orc")
        if mode == "compatible":
            require(snapshots["ordinary"] == artifacts and info == results["ordinary"],
                    "feature changed ordinary output")
        else:
            snapshots[mode], results[mode] = artifacts, info

    request = encoded([dict(version=1, top="DualFilter.xdl", libs=["Qualifier.xdl"],
                            params=dict(HOLD=hold), sim="rows.jsonl", emit=[*FORMATS, "ir"])]).encode()
    warm = launch(work, [typed, "--session-v1"])
    try:
        for mode, reuse in (("ordinary", False), ("typed", False), ("typed", True), ("ordinary", False)):
            (work/"Qualifier.xdl").write_text(marked if mode == "typed" else regular)
            warm.stdin.write(request)
            warm.stdin.flush()
            response = json.loads(warm.stdout.readline())
            snapshot = snapshots[mode]
            names = set(snapshot["ir"]["definitions"])
            require(response["ok"] and response["artifacts"] == snapshot
                    and set(response["rebuilt"]) == (set() if reuse else names)
                    and set(response["reused"]) == (names if reuse else set())
                    and response["plan_reused"] == reuse, f"incremental {mode} reuse={reuse}")
            verify_sim(response["trace"], rows, "interpreter")
    finally:
        finish(warm, 0)
    return results, snapshots
