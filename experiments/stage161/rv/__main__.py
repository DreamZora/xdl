"""Host-side RV32 checks. Only the compiler, runtime and inputs enter the sandbox."""
import argparse
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from experiments.r6b.local import BASE, SOURCES
from experiments.r6b.local.check import prepare
from experiments.r6b.local.faults import FAULTS
from experiments.stage133bind.sandbox import isolate
from experiments.stage78lang import require

TOP = "PipeCore32."
DESIGN = [Path(SOURCES[0]).name]
for child in SOURCES[1:]:
    DESIGN.extend(("--lib", Path(child).name))


def watches(rows):
    # Read the independently scheduled retirement and split-bus transactions.
    addi = rows[5][2]
    require((addi["retire"], addi["rd_we"], addi["rd"], addi["rd_data"]) == (1, 1, 5, 5), addi)
    yield "miss_x5", [
        dict(sample=6, path=TOP + "regs.x5", value=addi["rd_data"], transaction="commit@0x80000004"),
    ], [
        (6, "before", "writeback_en", 1, 1),
        (6, "before", "regs.rd", 5, 5),
        (6, "before", "regs.wd", 5, 5),
        (6, "before", "regs.we", 1, 0),
        (6, "after", "regs.x5", 5, 0),
        (7, "after", "regs.q1", 5, 0),
        (7, "after", "regs.q2", 5, 0),
    ]

    accept, _, jal = rows[316]
    reply, _, wait = rows[317]
    require(jal["retire"] and jal["fetch"] and jal["req_valid"] and accept["req_ready"], jal)
    require(jal["next_pc"] == jal["addr"] == BASE+16, jal)
    require(reply["rsp_valid"] and wait["rsp_ready"] and not reply["rsp_error"], reply)
    yield "drop_successor", [
        dict(sample=317, path=TOP + "killed", value=0, transaction="fetch@0x80000010"),
        dict(sample=318, path=TOP + "instruction", value=reply["rdata"], transaction="fetch@0x80000010"),
    ], [
        (317, "before", "predict", 1, 1),
        (317, "before", "taken", 1, 1),
        (317, "before", "successor", BASE+16, BASE+16),
        (317, "before", "fallthrough", BASE+16, BASE+16),
        (317, "after", "killed", 0, 1),
        (318, "before", "discard", 0, 1),
        (318, "before", "delivered", 1, 0),
        (318, "after", "instruction", reply["rdata"], jal["insn"]),
    ]


def exercise(exe, work):
    rows, _ = prepare()
    for source in map(Path, SOURCES):
        (work / source.name).write_bytes(source.read_bytes())
    with (work / "check.jsonl").open("w") as full, (work / "inputs.jsonl").open("w") as inputs:
        for i, (pins, after, before) in enumerate(rows):
            entry = dict(inputs=pins)
            print(json.dumps(entry), file=inputs)
            if i:
                entry["before"] = before
            print(json.dumps(entry | dict(expect=after)), file=full)

    prefix = [*isolate(exe, work), "/xdl"]

    def run(*args, status=0):
        proc = subprocess.run([*prefix, *args], timeout=60, text=True, capture_output=True)
        require(proc.returncode == status, (args, proc.returncode, proc.stderr[:300]))
        return proc

    for fault, reference, checks in watches(rows):
        file, old, new, expected = FAULTS[fault]
        sample, phase, signal, want, got = expected
        top = work / file
        original = top.read_text()
        require(original.count(old) == 1, old)
        (work / "writes.json").write_text(json.dumps(reference))
        for broken in (True, False):
            top.write_text(original.replace(old, new) if broken else original)
            result = run(*DESIGN, "--sim", "check.jsonl", status=int(broken))
            if broken:
                message = f"sample {sample} phase={phase} signal={signal} expected={want} actual={got}"
                require("E_MISMATCH: " + message in result.stderr, result.stderr)
            else:
                require(json.loads(result.stdout.splitlines()[-1])["checked"] == len(rows), fault)

            probes = sorted({pin for _, _, pin, *_ in checks})
            result = run(*DESIGN, "--sim", "inputs.jsonl",
                         *(arg for pin in probes for arg in ("--probe", TOP + pin)))
            trace = result.stdout.splitlines()
            for n, when, pin, correct, injected in checks:
                actual = json.loads(trace[n-1])[when][TOP + pin]
                require(actual == (injected if broken else correct), (fault, n, when, pin, actual))

        print(f"{fault}: {message}; {len(checks)} probes match both versions; restored {len(rows)} samples")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("exe", type=Path)
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        exercise(args.exe, Path(tmp))
