"""Compatibility observations made with the supplied, unpacked Linux executables."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess

from xumi_tools.coverage import require
from xumi_tools.project import digest, encoded

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
PHASES = ("baseline", "upgrade", "fresh", "rollback")
WIDTHS = range(1, 17)
ROOTS = ["lib", "stdlib"]
ARGS = ["Slot.xdl", "--library-root", "lib", "--library-root", "stdlib", "--image", "CODE=code.hex"]
REQUEST = dict(version=1, top="Slot.xdl", library_roots=ROOTS, images=dict(CODE="code.hex"))


def fingerprint(value):
    return sha256(encoded(value)).hexdigest()


def inventory(root):
    return {str(p.relative_to(root)): digest(p) for p in sorted(root.rglob("*")) if p.is_file()}


def lines(rows):
    return "".join(json.dumps(row, sort_keys=True) + "\n" for row in rows)


class Trial:
    """Retain command, requests, status and both raw streams, including refusals."""
    def __init__(self, directory, exe):
        self.out = directory
        self.app = directory / "工程 A"
        self.exe = exe
        self.logs = directory / "calls"
        self.logs.mkdir(parents=True)

    def run(self, name, *args, code=0, stdin="", cwd=None, error=None):
        case = self.logs / name
        case.mkdir()
        cwd = cwd or self.app
        cmd = [str(self.exe), *map(str, args)]
        (case / "command.json").write_bytes(encoded(dict(argv=cmd, cwd=str(cwd))))
        if stdin:
            (case / "stdin").write_text(stdin)
        p = subprocess.run(cmd, cwd=cwd, env={}, text=True, input=stdin, capture_output=True, timeout=30)
        for stream in ("stdout", "stderr"):
            (case / stream).write_text(getattr(p, stream))
        (case / "status").write_text(str(p.returncode) + "\n")
        require(p.returncode == code and (error in p.stderr if error else not p.stderr),
                (case, p.returncode, p.stderr[:500], p.stdout[:250]))
        return p.stdout


def samples(width):
    """One independent slot, with combinational tag read at the current address."""
    full = payload = 0
    mask = (1 << width) - 1
    # Reset under load, fill, stall, replace, drain, idle, refill, reset a full slot.
    for index, (reset, valid, take) in enumerate((
            (1, 1, 0), (0, 1, 0), (0, 1, 0), (0, 1, 0), (0, 1, 1), (0, 0, 1),
            (0, 0, 0), (0, 1, 1), (1, 1, 1), (0, 1, 0), (0, 0, 1), (0, 0, 1))):
        address = index % 4
        tag = (10, 165, 255, 0)[address]
        # Hold the same offered word from the first stalled edge until replacement.
        word = 2 if 2 <= index <= 4 else index
        data = (word * 137 + 0xA55A) & mask
        row = dict(inputs=dict(rst=reset, valid=valid, take=take, address=address, data=data))
        if index:
            row["before"] = dict(ready=int(not full or take), full=full, payload=payload, tag=tag)
        if reset:
            full = payload = 0
        else:
            if take:
                full = 0
            if valid and not full:
                full, payload = 1, data
        row["expect"] = dict(ready=int(not full or take), full=full, payload=payload, tag=tag)
        yield row


def stimulus(app):
    for w in WIDTHS:
        (app / f"w{w}.jsonl").write_text(lines(samples(w)))
    bad = list(samples(8))
    bad[2]["expect"]["payload"] ^= 1  # A stalled slot must not accept the new value.
    bad[4]["expect"]["payload"] ^= 1  # Prove the *first* error was selected.
    (app / "bad.jsonl").write_text(lines(bad))
    events = []
    for row in samples(8):
        before = row.get("before", dict(ready=None, full=None, payload=None, tag=10))
        for level, expect in ((0, before), (1, row["expect"]), (1, row["expect"]), (0, row["expect"])):
            events.append(dict(inputs=dict(row["inputs"], clk=level), expect=expect))
    (app / "events.jsonl").write_text(lines(events))
    return events
