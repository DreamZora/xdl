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
    lui = rows[3][2]
    require((lui["retire"], lui["rd_we"], lui["rd"], lui["rd_data"]) == (1, 1, 10, 4096), lui)
    addi = rows[5][2]
    require((addi["retire"], addi["rd_we"], addi["rd"], addi["rd_data"]) == (1, 1, 5, 5), addi)
    # The packed state starts with x1 at bit zero. No other registers have been written.
    before = lui["rd_data"] << (32 * (lui["rd"] - 1))
    after = before | (addi["rd_data"] << (32 * (addi["rd"] - 1)))
    writes = json.loads(Path(__file__).with_name("addi-writes.json").read_text())
    require(writes == [dict(sample=6, path=TOP + "regs.words", value=after,
                            transaction="commit@0x80000004")], writes)
    yield "miss_x5", writes, [
        (6, "before", "writeback_en", 1, 1),
        (6, "before", "regs.rd", 5, 5),
        (6, "before", "regs.wd", 5, 5),
        (6, "before", "regs.we", 1, 0),
        (6, "after", "regs.words", after, before),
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


def trace_updates(run, fault, broken, reference):
    _, _, _, (sample, phase, signal, expected, actual) = FAULTS[fault]
    depth = 2 if fault == "miss_x5" else 3
    args = ("trace", *DESIGN, "--sim", "inputs.jsonl", "--path", signal, "--sample", str(sample),
            "--phase", phase, "--limit", "256", "--reference", "writes.json", "--json")
    if broken:
        short = json.loads(run(*args, "--history", "0").stdout)
        require(short["reference"][0]["status"] == "outside_history", short["reference"])
    report = json.loads(run(*args, "--history", str(depth)).stdout)
    require(report["scope"] == "observed", report["scope"])
    updates = report["reference"]
    for update, check in zip(updates, reference, strict=True):
        path = check["path"]
        require(all(update[k] == check[k] for k in ("path", "sample", "transaction")), update)
        status = "matched"
        if broken:
            status = "wrong_value" if path == TOP + "killed" else "missing_write"
        require(update["status"] == status, update)
        before = {TOP + "regs.words": 4096 << (32 * 9), TOP + "instruction": 0x004002EF}.get(path, 0)
        after = {"matched": check["value"], "wrong_value": 1, "missing_write": before}[status]
        require((update["before"], update["after"]) == (before, after), update)
        clock = update["clock"]
        require(clock["edge"] == "rising" and clock["sample"] == check["sample"] and clock["triggered"], update)
        row, = [r for r in report["rows"] if r["via"] == "reference" and r["path"] == path]
        held = status == "missing_write"
        require(row["update"]["effect"] == ("hold" if held else "write"), row)
        require(row["choices"][0]["selected"] == ("else" if held else "then"), row)
        if path == TOP + "instruction":
            require(row["latest"]["sample"] == (316 if held else 318), row)

    def observe(path, at, when, value, line=None):
        found = [r for r in report["rows"] if r["path"] == TOP+path
                 and r["sample"] == at and r["phase"] == when]
        require(found and all(r["value"] == value for r in found), (path, at, when, found))
        if line is not None:
            require(any(r["driver"]["file"] == DESIGN[0] and r["driver"]["line"] == line for r in found),
                    (path, line, found))

    observe(signal, sample, phase, actual if broken else expected)
    if fault == "miss_x5":
        observe("regs.we", 6, "before", int(not broken), 117)
    else:
        observe("killed", 317, "after", int(broken), 136)
        observe("discard", 318, "before", int(broken))
        observe("delivered", 318, "before", int(not broken))


def exercise(exe, work, baseline):
    rows, _ = prepare()
    example = Path(__file__).with_name("addi.jsonl").read_text().splitlines()
    require([json.loads(s)["inputs"] for s in example] == [r[0] for r in rows[:7]], "addi inputs")
    for source in map(Path, SOURCES):
        (work / source.name).write_bytes(source.read_bytes())
    with (work / "check.jsonl").open("w") as full, (work / "inputs.jsonl").open("w") as inputs:
        for i, (pins, after, before) in enumerate(rows):
            entry = dict(inputs=pins)
            print(json.dumps(entry), file=inputs)
            if i:
                entry["before"] = before
            print(json.dumps(entry | dict(expect=after)), file=full)

    prefix = [*isolate(exe, work), "/xumi"]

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

            if not baseline:
                trace_updates(run, fault, broken, reference)

        print(f"{fault}: {message}; {len(checks)} probes match both versions; restored {len(rows)} samples")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("exe", type=Path)
    parser.add_argument("--baseline", action="store_true", help="replay only the original pin and probe checks")
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        exercise(args.exe, Path(tmp), args.baseline)
