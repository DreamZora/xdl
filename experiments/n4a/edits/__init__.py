"""Alternate the original native MCU with PollSoc and edit unused image words."""
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ...r5.edits import fingerprint, sources
from ...stage7d.long_session import encode
from ...stage8b.system import IMAGES, prepare
from .. import run

RAM, ROM = 0xa55a8011, 0x1255aa34
ORDER = ("basic", "poll", "data", "both", "invalid", "both", "data", "poll", "basic")


def replace_last(text, value):
    if len(text.splitlines()) not in (256, 1024) or len(text.splitlines()[-1]) != 8:
        raise ValueError("unexpected image depth or word format")
    return text[:-9] + (f"{value:08x}\n" if value is not None else "?\n")


def snapshot(baseline, label):
    data, code = baseline["data.hex"], baseline["code.hex"]
    if label in ("data", "both", "invalid"):
        data = replace_last(data, None if label == "invalid" else RAM)
    if label in ("both", "invalid"):
        code = replace_last(code, ROM)
    files = baseline | {"code.hex": code, "data.hex": data}
    if label in ("data", "both", "invalid"):
        manifest = json.loads(files["project.json"])
        manifest["images"] = {k: fingerprint(files[p]) for k, p in IMAGES.items()}
        files["project.json"] = json.dumps(manifest, indent=2)+"\n"
    return files


def expected_trace(rows, label):
    """The edited ROM tail repeats every 256 scan addresses. RAM has one last word."""
    h = sha256(b"[")
    for n, (pins, after, before) in enumerate(rows, 1):
        replace = {}
        if pins["scan"]:
            if pins["scan_addr"] == 1023 and label in ("data", "both"):
                replace["probe_ram"] = RAM
            if pins["scan_addr"] % 256 == 255 and label == "both":
                replace["probe_rom"] = ROM
        if replace:
            if any(after[k] == v for k, v in replace.items()):
                raise ValueError("guard edit is a no-op")
            after, before = after | replace, before | replace
        h.update(encode(dict(sample=n, before=before, after=after)).encode()+b",")
    checked = len(rows) if label == "basic" else 0
    h.update(encode(dict(engine="interpreter", status="ok", samples=len(rows), checked=checked)).encode())
    h.update(b"]}\n")
    return h.hexdigest()


def fixture(compiler, old):
    with TemporaryDirectory(prefix="xumi-n4a-base-") as tmp:
        work = Path(tmp)
        if old:
            case = prepare(work, "r4c", "basic")
            args, rows, report = case.args, case.rows, dict(samples=case.samples, scan=256)
        else:
            ports, args, report = run.execute(work, compiler)
            rows = ports.vectors
        files = {p.name: p.read_text() for p in work.iterdir() if p.is_file()}
    labels = ("basic",) if old else ("poll", "data", "both")
    traces = {key: expected_trace(rows, key) for key in labels}
    return files, args, report, traces


def decode(raw, files, trace):
    if trace is None:
        failure = json.loads(raw)
        diag = failure["diagnostic"]
        if (failure["ok"] is not False or "trace" in failure or "artifacts" in failure
                or diag["code"] != "E_IMAGE" or diag["primary"]["file"] != "data.hex"
                or diag["primary"]["line"] != 1024 or diag["secondary"]["file"] != "ScratchRam.xdl"
                or diag["instance"] != "PollSoc.scratch"):
            raise ValueError(f"unexpected invalid DATA response {raw[:300]}")
        return failure
    header, sep, body = raw.partition(b',"trace":')
    if not sep or sha256(body).hexdigest() != trace:
        raise ValueError(f"wrong execution or scan {raw[:160]}")
    reply = json.loads(header+b"}")
    mapping = reply["artifacts"]["map"]
    if (reply["ok"] is not True or reply["version"] != 1
            or mapping["sources"] != {k: fingerprint(s) for k, s in sources(files).items()}
            or mapping["images"] != {k: fingerprint(files[p]) for k, p in IMAGES.items()}
            or set(reply["artifacts"]) != {"sv", "v", "map", "ir"}):
        raise ValueError("incorrect source, image or artifact list")
    return reply
