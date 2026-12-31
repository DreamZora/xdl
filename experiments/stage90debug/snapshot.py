"""Verify one live buffer set against a saved copy before attributing a waveform."""
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from xumi_tools.coverage import require
from xumi_tools.project import ProjectError, build, digest, encoded
from xumi_tools.trace import Graph
from ..stage86projects import LEAF, oracle
from ..stage86projects.__main__ import check_reply, session_request
from . import PACK, TOP
from .wave import replay


def fingerprint(value):
    return sha256(encoded(value)).hexdigest()


def ask(root, exe, request, error=None):
    proc = subprocess.run([exe, "--session-v1"], input=json.dumps(request)+"\n",
                          cwd=root, capture_output=True, text=True, timeout=20)
    require(proc.returncode == int(bool(error)) and not proc.stderr, (error, proc.stderr))
    reply = json.loads(proc.stdout)
    require(reply["version"] == 1 and reply["ok"] is (error is None), reply.get("diagnostic"))
    if error:
        require(reply["diagnostic"]["code"] == error and "artifacts" not in reply, error)
    return reply


def verify(root, exe, req, mapping, verilog, error=None):
    (root/"dbg.json").write_bytes(encoded(mapping))
    (root/"dbg.v").write_text(verilog)
    args = [exe, req["top"]]
    for name in req["libs"]:
        args.extend(["--lib", name])
    for name in req["timing"]:
        args.extend(["--timing", name])
    for key, flag in (("libraries", "--library"), ("images", "--image")):
        for name, path in req[key].items():
            args.extend([flag, f"{name}={path}"])
    args.extend(["--verify-map", "dbg.json", "--verify-v", "dbg.v"])
    proc = subprocess.run(args, cwd=root, capture_output=True, text=True, timeout=20)
    if error:
        require(proc.returncode == 1 and not proc.stdout and f"{error}:" in proc.stderr,
                (error, proc.returncode, proc.stderr))
        return proc.stderr.strip()
    else:
        require(not proc.returncode and not proc.stderr and json.loads(proc.stdout) ==
                dict(ok=True, top="Capture", verified=["map", "v"]), proc.stderr)


def controls(root, exe, req, artifacts):
    """Separate source-only staleness, mixed RTL and an absent library member."""
    mapping, verilog = artifacts["netmap"], artifacts["v"]
    leaf = root / LEAF
    original = leaf.read_bytes()
    leaf.write_bytes(original + b"// no hardware change\n")
    new = ask(root, exe, req)["artifacts"]
    require(new["v"] == verilog and new["netmap"] != mapping, "not a source-only edit")
    comment = verify(root, exe, req, mapping, verilog, "E_STALE_MAP")
    leaf.unlink()
    missing = verify(root, exe, req, mapping, verilog, "E_IO")
    leaf.write_bytes(original)
    rtl = verify(root, exe, req, mapping, verilog.replace(">= limit", "> limit"), "E_STALE_RTL")
    return dict(comment=comment, missing=missing, rtl=rtl)


def inspect(editor, exe, ivl, *, strict=False, error=None, previous=None, probe=False):
    """Use the same buffers for V1 and an independent, disposable on-disk replay."""
    rows = list(oracle(strict=strict))
    with TemporaryDirectory(prefix="debug ") as directory:
        root = shutil.copytree(editor.root, Path(directory)/"project")
        request = session_request(root, exe)
        request["emit"] += ["ir", "netmap"]
        stimuli = root / request["sim"]
        stimuli.write_text("".join(json.dumps(row)+"\n" for row in rows))
        overlays = {str(root/name): text for name, text in editor.live.items()}
        reply = ask(root, exe, dict(request, overlays=overlays), error)
        for file, text in overlays.items():
            Path(file).write_text(text)
        saved = ask(root, exe, request, error)
        require(reply == saved, "V1 overlay and saved reply differ")
        files = {str(p.relative_to(root)): digest(p) for p in root.rglob("*.xum")}
        report = dict(versions=editor.versions.copy(), sources=files, stimulus=digest(stimuli),
                      inputs=fingerprint([row["inputs"] for row in rows]))
        if error:
            report["diagnostic"] = reply["diagnostic"]
            return report, None

        manifest = root / "xumi.toml"
        if strict:
            # Only this isolated checkout may repin the edited dependency.
            lock = root / "xumi.lock"
            before = lock.read_bytes()
            with editor.assertRaises(ProjectError) as caught:
                build(manifest, exe, locked=True)
            require(caught.exception.code == "E_LOCK" and before == lock.read_bytes(), "lock guard")
            build(manifest, exe, write_lock=True)
        project = build(manifest, exe, locked=True)
        trace = check_reply("strict" if strict else "initial", reply, project, rows)
        artifacts = reply["artifacts"]
        mapping = artifacts["netmap"]
        graph = {item["path"]: item["sha256"] for item in artifacts["source-graph"]["files"]}
        require(mapping["sources"] == graph == files, "wrong source snapshot")
        require(project.artifacts["ir"] == artifacts["ir"], "different saved IR")
        guards = {}
        if previous is not None:
            guards["previous"] = verify(root, exe, request, previous, artifacts["v"], "E_STALE_MAP")
        if probe:
            guards.update(controls(root, exe, request, artifacts))
        verify(root, exe, request, mapping, artifacts["v"])
        wave = replay(root, artifacts, rows, ivl, strict=strict)
        report.update(guards=guards, trace=trace, wave=wave, netmap=fingerprint(mapping),
                      verilog=mapping["outputs"]["v"]["sha256"], lock=digest(root/"xumi.lock"))
        return report, artifacts


def token(text, point):
    line = text.splitlines()[point["line"]-1]
    return line[point["column"]-1:point["end_column"]-1]


def locate(editor, artifacts, event, strict):
    """Follow both paths from the first mismatch through the live comparison."""
    ir, mapping = artifacts["ir"], artifacts["netmap"]
    # Query the same signal on the repaired snapshot without attaching the old failure.
    values = {} if strict else dict(expected=event["expected"], actual=event["actual"])
    trace = Graph(ir, mapping).trace(event["signal"], event["index"], event["phase"],
                                     edge="rising", history=0, **values)
    at = mapping["definitions"]["Encode"]
    require(at["source"] == PACK and at["at"] == dict(line=2, column=8, end_column=14)
            and token(editor.live[PACK], at["at"]) == "Encode",
            "renamed module source")
    rows = trace["rows"]
    candidates = [row for row in rows if row["path"] == "Capture.filter.compare.hit"]
    require([row["phase"] for row in candidates] == ["after", "before"], "missing phase")
    paths = {}
    for item in candidates:
        links = []
        cursor = item
        while True:
            links.append(cursor["path"])
            if cursor["parent"] is None:
                break
            cursor = rows[cursor["parent"]]
        paths[item["phase"]] = links[::-1]
    require("Capture.pending.buf.full" in paths["before"]
            and "Capture.pending.buf.full" not in paths["after"], "missed register")
    op = ">" if strict else ">="
    signal = mapping["definitions"][candidates[0]["definition"]]["signals"]["hit"]
    drive = signal["drivers"]["drive"]
    point = drive["source"]
    require(all(r["driver"] == dict(file=LEAF, op=op, kind="drive", **point) for r in candidates)
            and token(editor.live[LEAF], point) == op
            and token(artifacts["v"], drive["v"]) == f"(sample {op} limit)", "comparison spans")
    require(token(editor.live[TOP], rows[0]["driver"]) == "can_take", "mismatch driver")
    return dict(source=dict(file=LEAF, **point), verilog=drive["v"], operator=op,
                paths=paths, stopped=trace["stopped"], scope=trace["scope"])
