"""Cross-check replay with the pre-12a default compiler and a current default build."""
import argparse
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory


def invoke(binary, work, *args, data=None, status):
    result = subprocess.run([binary, *args], cwd=work, input=data, capture_output=True,
                            timeout=15, env={})
    if result.returncode != status or result.stderr:
        raise ValueError((binary, args, result.returncode, result.stderr, result.stdout[:512]))
    return json.loads(result.stdout)


def capture(binary, work, request, code):
    line = json.dumps(dict(version=1, capture=True, **request)).encode() + b"\n"
    reply = invoke(binary, work, "--session-v1", data=line, status=1)
    if reply["ok"] or reply["diagnostic"]["code"] != code:
        raise ValueError(reply["diagnostic"])
    return reply["bundle"]


def check(binary, work, bundle, reason=None):
    (work / "fault.json").write_text(json.dumps(bundle))
    reply = invoke(binary, work, "--replay-bundle", "fault.json", status=int(reason is not None))
    if reason:
        d = reply["diagnostic"]
        if reply["ok"] or d["code"] != "E_BUNDLE" or reason not in d["message"]:
            raise ValueError(d)
    elif not reply["ok"] or not reply["reproduced"] or reply["diagnostic"] != bundle["diagnostic"]:
        raise ValueError(reply)


def compare(old, new, work):
    req = dict(top="Blink.xdl", sim="short.jsonl")
    for source, name in (("next.xdl", req["top"]), ("short.jsonl", req["sim"])):
        (work / name).write_bytes((Path("examples/blink") / source).read_bytes())
    before = capture(old, work, req, "E_MISMATCH")
    current = capture(new, work, req, "E_MISMATCH")
    if before != current:
        raise ValueError("legacy blink bundle changed")
    streams = [capture(new, work, dict(req, stream_trace=flag), "E_MISMATCH")
               for flag in (False, True)]
    for path in req.values():
        (work / path).unlink()
    check(old, work, current)
    check(new, work, before)
    for bundle in streams:
        if bundle["prefix_sha256"] != before["prefix_sha256"]:
            raise ValueError("successful prefix changed")
        check(new, work, bundle)
        check(old, work, bundle, "unknown field")
    source = work / "T.xdl"
    source.write_text("module T(in channel: bit) {}")
    before, current = [capture(b, work, dict(top=source.name), "E_NAME") for b in (old, new)]
    source.unlink()
    for expected, other, bundle in ((old, new, before), (new, old, current)):
        check(expected, work, bundle)
        check(other, work, bundle, "first diagnostic or successful prefix differs")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xdl"))
    args = parser.parse_args()
    with TemporaryDirectory() as folder:
        compare(args.baseline.resolve(strict=True), args.compiler.resolve(strict=True), Path(folder))
    print("10 replays checked, including 4 expected cross-version rejections")
