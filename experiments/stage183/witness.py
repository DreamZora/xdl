"""Trace the different lane tares back from the first incorrect gate delivery."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.evidence_output import save_report
from experiments.stage133bind.sandbox import isolate
from experiments.stage141events.__main__ import expected
from experiments.stage177 import compare, indexed, probes, require
from .oracle import suite
from .system import design, invoke, json_result, replace, replay, request, session

LANES = ("sorter.decks.scale_a", "sorter.decks.scale_b")
CHARGES = [lane + ".parcel.charge[7:0]" for lane in LANES]
INPUTS = ("belt_clk", "gate_clk", "mass_a", "mass_b", "tare_a", "tare_b")
OUTPUTS = ("active", "ticket", "amount")
NAMES = [f"sorter.{pin}" for pin in INPUTS + OUTPUTS] + CHARGES


def inspect(path, rows, *, crossed):
    first = 1 if crossed else 3
    frames = indexed(path, NAMES, first, 12)
    meta = json.loads(path.with_suffix(".vcd.json").read_text())
    pins = {s["path"]: s for s in meta["signals"]}
    for lane, charge in zip(LANES, CHARGES, strict=True):
        pin = pins[charge]
        require(pin["instance"] == lane and pin["signal"] == lane + ".parcel"
                and Path(pin["source"]["file"]).name == "weigh.xum"
                and (pin["lsb"], pin["msb"], pin["width"]) == (0, 7, 8), pin)
    if crossed:
        require([f["sorter.amount"] for f in frames[:4]] == ["x"*8]*3 + ["0"*8], frames[:4])
    # Both phases see this row's new weights. The gate outputs, in contrast,
    # remain registered and can only reflect the first parcel at tick 23.
    for event in range(3, 13):
        inputs = rows[event-1]["inputs"]
        observe = {f"sorter.{name}": inputs[name] for name in INPUTS}
        for name, lane, other in zip(CHARGES, "ab", "ba", strict=True):
            tare = inputs["tare_" + (other if crossed else lane)]
            observe[name] = max(0, inputs["mass_" + lane] - tare)
        for phase in (0, 1):
            tick = 2 * (event-1) + phase
            want = rows[event-2+phase]["expect"]
            observe.update({f"sorter.{name}": want[name] for name in OUTPUTS})
            if crossed and tick == 23:
                observe["sorter.amount"] = 58
            compare(frames[tick - 2*(first-1)], observe, (path.name, tick))
    return dict(first=first, last=12, phases=len(frames),
                charge_a_at_4=int(frames[2*(3-first)][CHARGES[0]], 2),
                charge_b_at_8=int(frames[2*(5-first)][CHARGES[1]], 2),
                gate_at_22_23=[int(f["sorter.amount"], 2) for f in frames[-2:]])


def check(compiler: Path, cmd: list, case: Path, engine: str, out: Path, swapped: str) -> dict:
    require(not any(out.iterdir()), ("expected empty witness directory", out))
    rows = suite("net")
    job = request("net", engine) | {"capture": True}
    wave = ["wave", *design("net"), "--events", "net.jsonl", *probes(NAMES)]
    trigger = [*wave, "--on-failure", "--history", "11", "--out"]
    with TemporaryDirectory(dir=case) as tmp:
        work = Path(tmp)
        live = ["--replay-bundle", f"{work.name}/fault.json", "--verify-files"]
        fault = [*trigger, f"{work.name}/fault.vcd"]
        with replace(case / "dispatch.xum", swapped):
            first = replay(cmd, engine, "net", rows, fault=("amount", 52, 58))
            failed, = session(cmd, [job], code=1)
            diag = failed["diagnostic"]
            require(not failed["ok"] and failed["trace"] == expected(rows, engine)[:11], first)
            require(diag["code"] == "E_MISMATCH" and diag["event"] == dict(
                kind="event", index=12, phase="after", signal="amount",
                expected=52, actual=58, inputs=rows[11]["inputs"]), diag)
            bundle = failed["bundle"]
            require(bundle["request"] == job and bundle["diagnostic"] == diag
                    and bundle["prefix_sha256"], diag)
            files = {item["path"]: item["text"] for item in bundle["files"]}
            require(files["dispatch.xum"] == swapped and files["net.jsonl"] == (case / "net.jsonl").read_text(),
                    list(files))
            data = json.dumps(bundle, ensure_ascii=False) + "\n"
            save_report(work / "fault.json", data)
            captured = json_result(cmd, *live)
            require(captured["ok"] and captured["reproduced"] and captured["diagnostic"] == diag, captured)

            receipt = json_result(cmd, *fault, code=1)
            require(receipt["engine"] == "interpreter" and receipt["status"] == "failed"
                    and receipt["diagnostic"]["event"] == diag["event"], receipt)
            bad = inspect(work / "fault.vcd", rows, crossed=True)

            index = work / "fault.vcd.json"
            meta = json.loads(index.read_text())
            fields = {s["path"]: s for s in meta["signals"]}
            a, b = (fields[path] for path in CHARGES)
            a["instance"], b["instance"] = b["instance"], a["instance"]
            with replace(index, json.dumps(meta)):
                invoke(cmd, *fault, "--check", code=1, error="E_STALE")
            vcd = work / "fault.vcd"
            with replace(vcd, vcd.read_text() + "#24\n"):
                invoke(cmd, *fault, "--check", code=1, error="E_STALE")
            verified = json_result(cmd, *fault, "--check", code=1)
            require(verified == receipt | {"verified": True}, verified)

        stale = json_result(cmd, *live, code=1)
        require(not stale["ok"] and stale["diagnostic"]["code"] == "E_STALE"
                and "dispatch.xum" in stale["diagnostic"]["message"], stale)
        # Only the captured request is visible to this process, not even its VCD.
        save_report(out / "fault.json", data)
        isolated = [*isolate(compiler, out), "/xumi"]
        require(json_result(isolated, "--replay-bundle", "fault.json") == captured, diag)
        recovered, = session(cmd, [job])
        require(recovered["ok"] and "bundle" not in recovered
                and recovered["trace"] == expected(rows, engine), "repaired session")

        invoke(cmd, *fault, "--check", code=1, error="E_STALE")
        quiet = json_result(cmd, *trigger, f"{work.name}/unexpected.vcd")
        require(quiet["status"] == "passed" and quiet["checked"] == quiet["rows"] == len(rows)
                and quiet["wave"] is None and not list(work.glob("unexpected.vcd*")), quiet)
        fixed = [*wave, "--from", "3", "--to", "12", "--out", f"{work.name}/fixed.vcd"]
        result = json_result(cmd, *fixed)
        require(result["status"] == "passed" and result["checked"] == result["rows"] == len(rows)
                and json_result(cmd, *fixed, "--check") == result | {"verified": True}, result)
        good = inspect(work / "fixed.vcd", rows, crossed=False)
        for name in ("fault.vcd", "fault.vcd.json", "fixed.vcd", "fixed.vcd.json"):
            save_report(out / name, (work / name).read_text())
    return dict(engine=engine, first=first, bundle="fault.json", sources=sorted(files),
                replay=["live", "isolated"], recovered=len(rows),
                stale=["source", "instance_index", "vcd", "repaired_trigger"],
                wave=dict(engine=receipt["engine"], probes=NAMES, fault=bad, repaired=good))
