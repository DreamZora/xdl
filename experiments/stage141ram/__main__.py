"""Check cold and reused plans, image edits, errors within a batch and recovery."""
import argparse
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from ..iteration.standalone import isolated_run
from ..stage7d.engine_errors import complete, lines, observations
from ..stage72 import require
from ..stage87counter.__main__ import child, exchange
from . import CASES, ENGINES, prepare, request, success
from .oracle import ALTERNATE, COLORS, IMAGES, rows


def direct(root, exe):
    def run(*args, data=b"", status=0):
        p = subprocess.run([exe, *args], cwd=root, input=data, capture_output=True, timeout=60)
        require(p.returncode == status and not p.stderr, (args, p.returncode, p.stderr[:300]))
        return p.stdout
    return run


def check(run, root, project, case, engine):
    # Compare both CLI and V1 with the external model, not against one another.
    records = rows(case, 2053)
    (root / "long").write_bytes(lines(records))
    args = [case + ".xdl", "--engine", engine]
    if case == "palette":
        for key, path in IMAGES.items():
            args += ["--image", f"{key}={path}"]
    short = "short.jsonl" if case == "palette" else "samples.jsonl"
    demo = list(map(json.loads, (root / short).read_bytes().splitlines()))
    for seq, path in ((records, "long"), (demo, short)):
        actual = run(*args, "--sim", path, "--batch-size", "257")
        require(actual == complete(observations(seq), engine, "sim"), (case, engine, path))

    # The earlier mismatch must win over the next malformed line in the same batch.
    signal = "prior" if case == "palette" else "reading"
    edge = records[1025]
    value = edge["before"][signal]
    bad = edge | {"before": edge["before"] | {signal: value ^ 1}}
    (root / "wrong").write_bytes(lines(records[:1025] + [bad]) + b"{broken\n")
    demo_request = request(case, engine, short)
    queries = [request(case, engine, "long"), request(case, engine, "wrong"), demo_request]
    if case == "capture":
        # On the third sample the old coarse bits are unknown BEFORE
        # the falling edge writes them. The good trace masks them.
        trouble = list(map(json.loads, (root / "trouble.jsonl").read_bytes().splitlines()))
        # A prior comparison failure must also win over a later hardware fault.
        trouble[1]["expect"]["reading"] = 1
        (root / "earlier").write_bytes(lines(trouble))
        queries += [request(case, engine, "trouble.jsonl"), demo_request,
                    request(case, engine, "earlier"), demo_request]
    else:
        # A stale JIT plan would continue producing the correct new shade.
        mutant = (root / "palette.xdl").read_text().replace("read_new", "read_old")
        overlay = {str(project / "palette.xdl"): mutant}
        queries += [demo_request | dict(overlays=overlay), demo_request]
    replies = list(map(json.loads, run("--session-v1", data=lines(queries), status=1).splitlines()))
    require(len(replies) == len(queries), (case, engine, "reply count"))
    require(replies[0] == success(case, engine, records, False), (case, engine, "cold"))
    d = replies[1]["diagnostic"]
    want = dict(kind="sample", index=1026, phase="before", signal=signal, inputs=edge["inputs"],
                actual=value, expected=value ^ 1)
    require(replies[1]["ok"] is False and d["code"] == "E_MISMATCH" and d["event"] == want
            and d["primary"]["file"] == case + ".xdl" and d["secondary"]["line"] == 1026
            and replies[1]["trace"] == observations(records[:1025]), (case, engine, d))
    require(replies[2] == success(case, engine, demo, True), (case, engine, "recovery"))
    d = replies[3]["diagnostic"]
    if case == "capture":
        require(replies[3]["ok"] is False and d["code"] == "E_UNINITIALIZED"
                and d["event"] == dict(kind="sample", index=3)
                and "reading" in d["message"] and d["primary"]["file"] == "capture.xdl"
                and d["secondary"]["line"] == 3 and replies[3]["trace"] == observations(demo[:2]),
                (case, engine, d))
        require(replies[4] == success(case, engine, demo, True), (case, engine, "unknown recovery"))
        earlier = dict(kind="sample", index=2, phase="after", signal="reading",
                       inputs=demo[1]["inputs"], actual=0, expected=1)
        first = replies[5]["diagnostic"]
        require(replies[5]["ok"] is False and first["code"] == "E_MISMATCH" and first["event"] == earlier
                and replies[5]["trace"] == observations(demo[:1]), (case, engine, first))
        require(replies[6] == replies[4], (case, engine, "prior mismatch recovery"))
    else:
        diff = dict(kind="sample", index=2, phase="after", signal="preview", inputs=demo[1]["inputs"],
                    actual=1, expected=2)
        require(replies[3]["ok"] is False and d["code"] == "E_MISMATCH" and d["event"] == diff
                and replies[3]["trace"] == observations(demo[:1]), (case, engine, d))
        require(replies[4] == success(case, engine, demo, False), (case, engine, "overlay recovery"))
    print(case, engine, len(records), "samples; first mismatch 1026;", d["code"], d["event"]["index"],
          "recovered")


def edit_image(root, exe, engine):
    """Change bytes under the same image key and path in a live process."""
    req = lines([request("palette", engine, "edit")])
    with child(root, exe, 1) as proc:
        for colors, hit in [(COLORS, False), (ALTERNATE, False), (None, None),
                            (ALTERNATE, True), (COLORS, False)]:
            text = "0\nx\n" if colors is None else "".join(f"{word:x}\n" for word in colors)
            (root / IMAGES["COLORS"]).write_text(text)
            seq = rows("palette", 260, colors or COLORS)
            (root / "edit").write_bytes(lines(seq))
            reply = json.loads(exchange(proc, req, False)[0])
            if colors is None:
                d = reply["diagnostic"]
                require(reply["ok"] is False and d["code"] == "E_IMAGE"
                        and d["primary"]["file"] == "colors.hex" and d["primary"]["line"] == 2, d)
            else:
                require(reply == success("palette", engine, seq, hit), (engine, colors, hit))
    print("palette", engine, "changed, rejected invalid image, reused, reverted")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--static-orc", action="store_true")
    args = parser.parse_args()
    exe = args.compiler.resolve(strict=True)
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        prepare(root)
        run = isolated_run(root, exe, runtime=()) if args.static_orc else direct(root, exe)
        for engine in ENGINES:
            for case in CASES:
                check(run, root, Path("/project") if args.static_orc else root, case, engine)
            edit_image(root, exe, engine)


if __name__ == "__main__":
    main()
