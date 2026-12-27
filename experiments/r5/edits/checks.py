"""Reject stale delivery bundles and distinguish static and observed wiring faults."""
import json

from ...stage5.runner import edit
from ...stage7a.runner import invoke, success
from ...stage7d.long_session import encode

FAULTS = {
    "width": ("psel = select_uart,", "psel = bridge.pwdata,"),
    "select": ("psel = select_uart,", "psel = bridge.psel,"),
    "mtval": ("drive mtval = soc.mtval", "drive mtval = soc.mepc"),
}


def inject(files, fault):
    return files | {"Mcu.xdl": edit(files["Mcu.xdl"], *FAULTS[fault])}


def diagnostic(reply, files, rows, fault):
    if reply["ok"] is not False or "artifacts" in reply:
        raise ValueError(f"{fault}: expected rejection without artifacts")
    diag = reply["diagnostic"]

    def span(key, path, token):
        p = diag[key]
        line = files[path].splitlines()[p["line"]-1]
        if p["file"] != path or line[p["column"]-1:p["end_column"]-1] != token:
            raise ValueError(f"{fault}: incorrect source span {p}")
        return p

    changed = files["Mcu.xdl"].split(FAULTS[fault][1])[0].count("\n") + 1
    result = dict(code=diag["code"], instance=diag["instance"], edited_line=changed)
    if fault == "width":
        if (diag["code"] != "E_TYPE" or diag["instance"] != "NativeMcu.board.uart"
                or "trace" in reply or diag["event"] is not None):
            raise ValueError("wrong UART port diagnostic")
        primary = span("primary", "Mcu.xdl", "pwdata")
        if primary["line"] != changed:
            raise ValueError("diagnosed the wrong UART binding")
        return result | dict(primary=primary, secondary=span("secondary", "ApbUart.xdl", "psel"))

    signal = {"select": "tx", "mtval": "mtval"}[fault]
    event = diag["event"]
    if (diag["code"] != "E_MISMATCH" or diag["instance"] != "NativeMcu"
            or event["signal"] != signal or event["phase"] != "after"
            or event["kind"] != "sample" or not 1 <= event["index"] <= len(rows)):
        raise ValueError(f"{fault}: wrong observed failure {event}")
    n = event["index"]
    pins, post, _ = rows[n-1]
    expected = [dict(sample=i, after=a, before=b) for i, (_, a, b) in enumerate(rows[:n-1], 1)]
    if (encode(reply["trace"]) != encode(expected) or event["inputs"] != pins
            or event["expected"] != post[signal] or event["actual"] == event["expected"]
            or fault == "mtval" and event["actual"] != post["mepc"]):
        raise ValueError(f"{fault}: incorrect prefix or witness")
    return result | dict(primary=span("primary", "NativeMcu.xdl", signal), signal=signal,
                         sample=n, expected=event["expected"], actual=event["actual"])


def save(work, label, bundle):
    (work / (label+".map")).write_text(encode(bundle["map"]))
    for ext in ("v", "sv"):
        (work / (label+"."+ext)).write_text(bundle[ext])


def verify(work, cmd, label, *, error=None, stale_rtl=None):
    args = ["--verify-map", label+".map"]
    for ext in ("sv", "v"):
        base = stale_rtl[0] if stale_rtl and stale_rtl[1] == ext else label
        args.extend(["--verify-"+ext, base+"."+ext])
    proc = invoke(work, cmd, *args)
    if error:
        if (proc.returncode != 1 or proc.stdout or not all(s in proc.stderr for s in error)):
            raise ValueError(f"expected {error}, got {proc.stderr[:200]}")
    elif json.loads(success(proc)) != dict(ok=True, top="NativeMcu", verified=["map", "sv", "v"]):
        raise ValueError("incomplete RTL/map verification")


def stale(work, cmd, label, bundle):
    # The source or hex bytes change but the logic and image words do not.
    for path, owner in (("Mcu.xdl", "Mcu.xdl"), ("code.hex", "CODE"), ("data.hex", "DATA")):
        file = work / path
        original = file.read_bytes()
        try:
            file.write_bytes(original + b"\n")
            verify(work, cmd, label, error=("E_STALE_MAP", f'changed input "{owner}"'))
        finally:
            file.write_bytes(original)
    wrong = bundle["map"] | {"paths": bundle["map"]["paths"] | {"NativeMcu.board": "BootRom"}}
    save(work, "bad", bundle | {"map": wrong})
    verify(work, cmd, "bad", error=("E_STALE_MAP", "paths"))
    verify(work, cmd, label)
