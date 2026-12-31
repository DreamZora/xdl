"""Check submitted source against the precommitted Capture evidence."""
import json
from pathlib import Path
import subprocess
from time import perf_counter_ns

from ..__main__ import digest, encode, first, generate, pack
from ..reference import OUTPUTS

from experiments.holdout import original

HERE = original(Path(__file__).resolve().parents[1]) / "check"
BASE = HERE.parent
SEAL = "ed47ba33b9df922d78cbf7b5c803babbe9b8008e8da73fee7e0498a6ad1660c0"
SOURCES = ("Capture.xdl", "Stamp.xdl", "Ledger.xdl")
FORMATS = ("sv", "v", "rtlil", "gates")


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def prepare(work, mode, src):
    require(not any(work.iterdir()), "use an empty work directory")
    require(digest(BASE/"seal.json") == SEAL, "different precommitted seal")
    expected = json.loads((BASE/"seal.json").read_text())
    require(generate(work) == expected, "different questions, inputs or oracle")
    require({p.name for p in src.glob("*.xdl")} == set(SOURCES), "expected exactly three XDL files")
    for name in SOURCES:
        (work/name).write_bytes((src/name).read_bytes())
    rows = [json.loads(s) for s in (work/f"{mode}.jsonl").read_text().splitlines()]
    (work/"stimulus.jsonl").write_text("".join(encode(dict(inputs=r["inputs"]))+"\n" for r in rows))
    return [r["expect"] for r in rows], expected[mode]


class Audit:
    def __init__(self, work, compiler):
        self.work = work
        self.compiler = compiler
        self.stats = {}
        self.logs = work/"logs"
        self.logs.mkdir()

    def call(self, label, *cmd, error=None):
        require(label not in self.stats, label)
        log = self.logs / label
        record = [str(a) if a != self.compiler else "xdl" for a in cmd]
        (self.logs / (label+".args")).write_text(encode(list(map(str, cmd)))+"\n")
        start = perf_counter_ns()
        proc = subprocess.run(["/usr/bin/time", "-q", "-f", "%M", "-o", str(log)+".rss", *cmd],
                              capture_output=True, cwd=self.work, timeout=90)
        ns = perf_counter_ns() - start
        out, err = Path(str(log)+".out"), Path(str(log)+".err")
        out.write_bytes(proc.stdout)
        err.write_bytes(proc.stderr)
        self.stats[label] = dict(command=record, ns=ns, peak_kib=int(Path(str(log)+".rss").read_text()),
                                 rc=proc.returncode, stdout=digest(out), stderr=digest(err), size=len(proc.stdout))
        if proc.stderr:
            self.stats[label]["diagnostic"] = proc.stderr.decode()
        if error is not None:
            require(proc.returncode == 1 and error in proc.stderr.decode(), (label, proc.stderr[:400]))
        else:
            require(not proc.returncode and not proc.stderr, (label, proc.returncode, proc.stderr[:400]))
        return proc.stdout.decode()

    def xdl(self, label, *args, error=None):
        return self.call(label, self.compiler, SOURCES[0], "--lib", SOURCES[1], "--lib", SOURCES[2],
                         *args, error=error)


def decode(text, n, checked):
    rows = [json.loads(line) for line in text.splitlines()]
    summary = dict(status="ok", engine="interpreter", checked=checked, events=n)
    require(len(rows) == n+1 and encode(rows.pop()) == encode(summary), "bad trace length or footer")
    for i, r in enumerate(rows, 1):
        require(r.keys() == {"event", "after"} and type(r["event"]) is int and r["event"] == i,
                f"unexpected event {i}")
    return [row["after"] for row in rows]


def interpret(audit, mode, expected):
    out = audit.xdl("replay", "--events", f"{mode}.jsonl")
    rows = decode(out, len(expected), len(expected))
    diff = first(expected, rows)
    require(diff is None, f"wrong interpreter result {diff}")
    require(not audit.xdl("implicit", "--sim", "stimulus.jsonl", error="E_TARGET"), "implicit output")
    return out


def compare_pins(expected, text):
    rows = text.splitlines()
    require(len(rows) == len(expected), f"hardware yielded {len(rows)} events")
    width = sum(OUTPUTS.values())
    observed = []
    for i, line in enumerate(rows, 1):
        number, data = line.split()
        require(number == str(i) and len(data) == width and not set(data)-set("01"),
                f"unexpected or unknown output at {line}")
        row = {}
        for name, bits in OUTPUTS.items():
            row[name], data = int(data[:bits], 2), data[bits:]
        observed.append(row)
    diff = first(expected, observed)
    if not diff:
        require(text == "".join(f"{i} {pack(r, OUTPUTS)}\n" for i, r in enumerate(expected, 1)),
                "unaccounted output")
    return diff
