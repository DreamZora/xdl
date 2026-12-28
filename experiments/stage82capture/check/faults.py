"""Change one expression at a time in a sandbox and check sealed first differences."""
from . import compare_pins, decode, digest, first, require
from .hardware import replay


def changes(mode):
    faults = {
        "threshold": ("Stamp.xdl", "amplitude >= 160", "amplitude >= 161"),
        "repeat": ("Capture.xdl", "delivered = samples.valid & take", "delivered = samples.valid"),
        "sample_bit": ("Capture.xdl", "cat(stamp.crossed, amplitude)", "cat(stamp.crossed, amplitude ^ 1)"),
        "id_bit": ("Capture.xdl", "cat(stamp.next_id,", "cat(stamp.next_id ^ 1,"),
    }
    if mode == "modified":
        faults.update(rearm=("Stamp.xdl", "amplitude <= 96", "amplitude <= 95"),
                      all=("Ledger.xdl", "next sum = hit ?", "next sum = delivered ?"))
    return faults


def faults(audit, mode, expected, contract, clean):
    result = {}
    for tag, (name, old, new) in changes(mode).items():
        source = audit.work/name
        original = source.read_bytes()
        require(original.count(old.encode()) == 1, f"unexpected expression for {tag}")
        source.write_bytes(original.replace(old.encode(), new.encode()))
        want = contract["faults"][tag]
        try:
            full = audit.xdl(tag, "--events", "stimulus.jsonl")
            rows = decode(full, len(expected), 0)
            diff = first(expected, rows)
            require(diff == want, f"{tag} first difference {diff} != {want}")
            err = "E_MISMATCH: event {event} signal={port} expected={expected} actual={observed} ".format(**want)
            checked = audit.xdl(tag+"-stop", "--events", mode+".jsonl", error=err)
            prefix = "".join(clean.splitlines(keepends=True)[:want["event"]-1])
            require(checked == prefix, f"wrong trace prefix for {tag}")
            for fmt in ("v", "sv"):
                label = tag+"-"+fmt
                filename = label+"."+fmt
                (audit.work/filename).write_text(audit.xdl(label, "--emit", fmt))
                replay(audit, mode, label, filename, expected, fault=want)
                actual = (audit.work/(label+".actual")).read_text()
                require(compare_pins(rows, actual) is None, f"{label} differs from faulty interpreter")
            result[tag] = dict(file=name, mutated=digest(source), first=diff)
        finally:
            source.write_bytes(original)
        fixed = audit.xdl(tag+"-restored", "--events", mode+".jsonl")
        require(fixed == clean, f"replay after {tag} differs")
    for fmt in ("sv", "v", "rtlil", "gates", "netmap"):
        text = audit.xdl("recovered-"+fmt, "--emit", fmt)
        require(text == (audit.logs/(fmt+".out")).read_text(), f"recovery changed {fmt}")
    return result
