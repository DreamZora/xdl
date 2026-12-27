"""Run faulty hardware to its first visible difference from the audited two-job trace."""
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from . import layout, project


def cases():
    first, second = layout.JOBS
    yield "premature", "ConvDevice", [
        ("let finish = busy & engine.finished", "let finish = busy & engine.store")
    ], (4, 1, 2)
    yield "identity", "ConvDevice", [
        ("finish ? configured : completed", "finish ? (configured -% 1) : completed")
    ], (16, 1, 0)
    yield "stale", "ConvEngine", [
        ("reg running: bit = 0", "reg running: bit = 0\n        reg second: bit = 0"),
        ("next running =", "next second = clear ? !second : second\n        next running ="),
        ("layer.out_value), save)", "layer.out_value), save & (second | (layer.out_addr != 0)))")
    ], (1024, second.sums[0] & 0xffffffff, first.sums[0] & 0xffffffff)


def first_difference(proc, rows):
    fetch = None
    for n, (_, after, before) in enumerate(rows, 1):
        line = proc.stdout.readline()
        if not line:
            raise ValueError(f"mutation stopped at {n} before any observed difference")
        observed = json.loads(line)
        if observed.get("sample") != n:
            raise ValueError(f"unexpected sample {n}")
        if before and before["m0_arvalid"] and before["m0_arready"] and before["m0_arprot"] == 4:
            fetch = before["m0_araddr"]
        for phase, expected in (("before", before), ("after", after)):
            got = observed[phase]
            if got == expected:
                continue
            if (phase != "after" or not before["s3_arvalid"] or not before["s3_arready"]
                    or not after["s3_rvalid"] or got.keys() != expected.keys()
                    or [k for k in got if got[k] != expected[k]] != ["s3_rdata"]):
                raise ValueError(f"unexpected discrepancy at {n} {phase}")
            return dict(sample=n, phase=phase, pin="s3_rdata", pc=fetch,
                        address=before["s3_araddr"], expected=expected["s3_rdata"],
                        actual=got["s3_rdata"])
    raise ValueError("mutation escaped")


def run(work, compiler, rows, tasks):
    differences = {}
    for name, module, changes, expected in cases():
        with TemporaryDirectory() as root:
            directory = Path(root)
            _, args = project.prepare(directory)
            file = directory/(module + ".xdl")
            text = file.read_text()
            for old, new in changes:
                if text.count(old) != 1:
                    raise ValueError(f"mutation site moved: {old}")
                text = text.replace(old, new)
            file.write_text(text)
            command = [compiler.resolve(), *args, "--sim", (work/"vectors.jsonl").resolve(),
                       "--batch-size", "128"]
            with subprocess.Popen(command, cwd=directory, stdout=subprocess.PIPE) as proc:
                try:
                    diff = first_difference(proc, rows)
                finally:
                    if proc.poll() is None:
                        proc.terminate()
            if ((diff["address"]-layout.DEVICE, diff["expected"], diff["actual"]) != expected
                    or not layout.ROM <= diff["pc"] < layout.ROM+1024):
                raise ValueError(f"{name}: unexpected failure {diff}")
            task = tasks[int(name == "stale")]
            if not task["start"] < diff["sample"] < task["ack"]:
                raise ValueError(f"{name}: wrong task")
            if name == "premature" and not task["start"]+136 < diff["sample"] < task["last_store"]:
                raise ValueError("premature: wrong status interval")
            source = (work/file.name).read_text()
            location = source[:source.index(changes[-1][0])].count("\n")+1
            differences[name] = dict(diff, unit=module, source_line=location, job=task["name"])
    return differences
