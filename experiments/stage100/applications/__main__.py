"""Replay application oracles with CLI, buffered V1 and trace-first V1 delivery."""
import argparse
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from ...stage6a.oracle import vectors_text
from ...stage72 import encode, require
from ...stage74 import encoded, expect
from ...stage87counter.__main__ import child
from ...stage91.state.__main__ import vectors
from ...stage95.hold.oracle import loom
from ...stage96 import pipeline
from ...stage97.additions.dual.oracle import example
from ...stage98.properties.oracle import expected, stimuli
from ...stage99.apps.calibrator import oracle as calibration

FORMATS = ("v", "sv", "rtlil", "gates")
APP = "experiments/stage99/apps/calibrator"
CELLS = "experiments/stage99/cells"


def cases(work):
    yield "loom", dict(top="experiments/stage95/hold/reuse/loom.xdl",
                       library_roots=["experiments/stage95/range/lib"]), loom()
    plan, _ = pipeline(5, 17)
    yield "pipeline", dict(top="experiments/stage96/pipeline.xdl", params=plan.params,
                           libs=["experiments/stage96/slot.xdl"]), map(json.loads, vectors_text(plan).splitlines())
    table = "experiments/stage97/additions/dual"
    top = table + "/lookup_pair.xdl"
    events = vectors(example(Path(top).read_text(), 8, 3), True)[0]
    yield "lookup_pair", dict(top=top, library_roots=[table + "/lib"]), map(json.loads, events.splitlines())
    yield "merge", dict(top="experiments/stage98/properties/Merge.xdl",
                        library_roots=["stdlib"]), expected(stimuli())
    for n in (1, 2):
        yield f"calibrator{n}", dict(
            top=APP + "/calibrator.xdl",
            library_roots=[f"{APP}/lib/{n}", "experiments/stage97/protocols/apb/lib"],
            extensions=[f"{CELLS}/{n}"], extension_lock=str(work / f"cells{n}.lock"),
            images={"LEVELS": str(work / "levels.hex")},
        ), calibration.vectors(n, n)


def cli(exe, request):
    args = [exe, request["top"]]
    for key, option in (("library_roots", "--library-root"), ("extensions", "--extension"), ("libs", "--lib")):
        for item in request.get(key, []):
            args += [option, item]
    for key, option in (("images", "--image"), ("params", "-P")):
        for name, value in request.get(key, {}).items():
            args += [option, f"{name}={value}"]
    if "extension_lock" in request:
        args += ["--extension-lock", request["extension_lock"]]
    return args


def check_files(work, cmd, artifacts):
    verify = [*cmd, "--verify-map", work / "netmap"]
    (work / "netmap").write_bytes(encoded(artifacts["netmap"]))
    for fmt in FORMATS:
        (work / fmt).write_bytes(artifacts[fmt].encode())
        verify += ["--verify-" + fmt, work / fmt]
    result = json.loads(subprocess.check_output(verify, timeout=30))
    require(result["ok"] and set(result["verified"]) == {"map", *FORMATS}, "incomplete map check")


def replay(work, exe, exchange, name, project, rows):
    mode = "events" if name == "lookup_pair" else "sim"
    stimulus = work / (name + ".jsonl")
    lines = [encoded(r) for r in rows]
    stimulus.write_bytes(b"".join(lines))
    trace = expect(lines, mode == "events")
    cmd = cli(exe, project)
    actual = subprocess.check_output([*cmd, "--" + mode, stimulus], timeout=30)
    require(actual == trace, f"{name}: CLI differs from oracle")
    req = dict(project, version=1, emit=[*FORMATS, "netmap"], **{mode: str(stimulus)})
    first = exchange(name, req)
    repeat = exchange(name + "-stream", dict(req, stream_trace=True))
    for reply in (first, repeat):
        require(reply["ok"], f"{name}: {reply.get('diagnostic')}")
        require(b"".join(map(encoded, reply["trace"])) == trace, f"{name}: V1 differs from oracle")
    require(not first["plan_reused"] and repeat["plan_reused"] and not repeat["rebuilt"],
            f"{name}: bad plan reuse")
    require(next(iter(repeat)) == "trace", f"{name}: missing trace-first framing")
    bundle = first["artifacts"]
    require(encoded(bundle) == encoded(repeat["artifacts"]), f"{name}: cold/warm artifact mismatch")
    check_files(work, cmd, bundle)
    paths = bundle["netmap"]["paths"]
    if name == "pipeline":
        require(set(paths) == {"pipeline", *(f"pipeline.u$gen${i}" for i in range(5))}, paths)
    stats = dict(mode=mode, rows=len(lines), paths=len(paths),
                 bytes={f: len(bundle[f].encode()) for f in FORMATS})
    return req, first, stats


def changed_inputs(exchange, image, original, req):
    # Keep the path fixed, but replace the first ROM word in the live session.
    require(original.startswith(b"01\n"), "first calibration entry changed")
    image.write_bytes(b"02\n" + original[3:])
    wrong = exchange("changed-image", req)
    event = wrong["diagnostic"]["event"]
    require(not wrong["ok"] and wrong["diagnostic"]["code"] == "E_MISMATCH"
            and event["index"] == 7 and event["signal"] == "prdata"
            and event["phase"] == "before" and event["actual"] == 7 and event["expected"] == 6
            and len(wrong["trace"]) == 6, "changed ROM not observed")
    image.write_bytes(original)
    stale = exchange("stale-lock", dict(req, extensions=[CELLS + "/2"]))
    require(not stale["ok"] and stale["diagnostic"]["code"] == "E_LOCK"
            and "artifacts" not in stale and "trace" not in stale, "stale lock accepted")
    return event


def run(work, exe):
    records, replies = {}, {}
    image = work / "levels.hex"
    original = Path(APP + "/levels.hex").read_bytes()
    image.write_bytes(original)
    for n in (1, 2):
        subprocess.run([exe, "--extension", f"{CELLS}/{n}", "--emit", "extension-lock",
                        "-o", work / f"cells{n}.lock"], check=True, timeout=30)

    with child(".", exe, 1) as proc:
        def exchange(name, req):
            proc.stdin.write(encoded(req))
            proc.stdin.flush()
            reply = replies[name] = proc.stdout.readline()
            require(reply.endswith(b"\n"), f"{name}: broken V1 record")
            return json.loads(reply)

        for name, project, rows in cases(work):
            req, first, records[name] = replay(work, exe, exchange, name, project, rows)
            if name == "calibrator1":
                old_req, original_reply = req, first
                event = changed_inputs(exchange, image, original, req)
        recovered = exchange("restore", old_req)
        require(recovered["ok"], "rollback failed")
        for key in ("artifacts", "trace"):
            require(encoded(recovered[key]) == encoded(original_reply[key]), f"rollback changed {key}")
        records["recovery"] = dict(first_difference=event, rejected="E_LOCK", restored=True)
    return records, replies


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("candidate", type=Path)
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        baseline, old = run(Path(tmp), args.baseline)
        candidate, new = run(Path(tmp), args.candidate)
    require(baseline == candidate and old.keys() == new.keys(), "different inventories")
    for name, data in old.items():
        require(data == new[name], f"{name}: V1 bytes changed")
    print(encode(dict(replies=len(new), cases=candidate)).decode(), end="")


if __name__ == "__main__":
    main()
