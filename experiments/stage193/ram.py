"""Edit a RAM image, restore a portable proposal, then decode the actual bytes."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from experiments.evidence_output import new_report, save_report
from experiments.stage133bind.sandbox import libs
from experiments.stage175.native import check as ice
from experiments.stage175.native.layout import audit
from experiments.stage175.native.run import implement
from experiments.stage175.native.verify import require
from experiments.stage181.native import check as gm
from experiments.stage186.benchmark.cases import compare, inspect

SEED = 41
TARGETS = {"ice40": ("hx1k", "tq144"), "gatemate": (gm.PART, gm.PACKAGE)}


def change(source, dest, before, after):
    text = source.read_text()
    require(text.count(before) == 1, f"missing unique edit site in {source}: {before}")
    save_report(new_report(dest), text.replace(before, after))


def fixture(source, part, package):
    source.mkdir()
    if part == gm.PART:
        gm.fixture("masked_bank", source)
        words = (source / "table.hex").read_text()
        require(words.startswith("017\n"), words[:4])
        save_report(new_report(source / "edit.hex"), "016\n" + words[4:])
        change(source / "masked_bank.toml", source / "edit.toml", '"table.hex"', '"edit.hex"')
        return ["masked_bank.toml"], ["edit.toml"], None

    pins, case = ice.fixture(source, part, "workload")
    ice.write(source / "pins.json", dict(part=part, package=package, pins=pins))
    save_report(new_report(source / "board.xumt"), "timing for Ram { clock clk = 25MHz }\n")
    words = (source / "data.hex").read_text().splitlines()
    require(len(words) == 256, len(words))
    words[173] = f"{int(words[173], 16) ^ (1 << 11):04x}"
    save_report(new_report(source / "edit.hex"), "\n".join(words) + "\n")
    base = [case.filename, *case.args, "--timing", "board.xumt"]
    return base, ["DATA=edit.hex" if arg == "DATA=data.hex" else arg for arg in base], case


def resident(xumi, data, source, base, edit, live):
    command = ["bwrap", "--die-with-parent", "--unshare-all", "--clearenv", "--tmpfs", "/tmp",
               "--ro-bind", xumi, "/xumi", *libs([xumi]), "--ro-bind", source, "/input",
               "--chdir", "/input", "--ro-bind", data, "/data", "--bind", live, "/out",
               "/xumi", "implement", "--session", "--device-data", "/data"]
    requests = {"original": [*base, "--checkpoint"], "edited": edit, "restored": base}
    lines = [json.dumps([*argv, "--seed", str(SEED), "--pins", "pins.json", "--out", f"/out/{key}"])
             for key, argv in requests.items()]
    run = subprocess.run(command, input="\n".join(lines) + "\n", text=True,
                         capture_output=True, timeout=720)
    save_report(new_report(live.parent / "replies.jsonl"), run.stdout)
    require(run.returncode == 0, run.stderr[-2000:])
    reports = {}
    for key, line in zip(requests, run.stdout.splitlines(), strict=True):
        require(json.loads(line)["status"] == "ok", line[:2000])
        report = inspect(live / key, line, source, "ram", SEED)
        if key != "original":
            delta = report["incremental"]
            require(delta["action"] == "reuse" and delta["reused_edges"] == report["switches"]
                    and list(delta["changed_parameter_bits"].values()) == [1], delta)
        reports[key] = report
    require((live / "original/image.bit").read_bytes() != (live / "edited/image.bit").read_bytes(),
            "initialization change missing from image")
    compare(live / "original", live / "restored", reports["restored"])
    return reports


def ice_replay(out, data, source, live, case):
    pins = json.loads((source / "pins.json").read_bytes())["pins"]
    result = {}
    for key in ("original", "edited", "restored"):
        work = out / key
        work.mkdir()
        record = ice.decode(work, live / key / "image.bit", "hx1k", "tq144", pins,
                            case.module, case.outputs, ram=True)
        require(record["clock_pads"] == [pins["clk"]], record)
        if key == "edited":
            # Keep the old storage and pad oracles as the negative control.
            reject = ice.replay(work, case, record, rejection="RAM[173]")
            change(work / "bench.v", work / "edit.v", "words[i] = initial_word(i);",
                   "words[i] = initial_word(i) ^ ((i == 173) ? 16'h0800 : 16'h0000);")
            change(work / "ram_probe.v", work / "storage.v", "16'h9e37 * i + 16'h5a91;",
                   "(16'h9e37 * i + 16'h5a91) ^ ((i == 173) ? 16'h0800 : 16'h0000);")
            ice.command(work, "iverilog", "-g2005", "-DNO_ICE40_DEFAULT_ASSIGNMENTS",
                        "-s", "bench", "-s", "ram_probe", "-o", "edit.vvp",
                        "chip.v", "cells_sim.v", "edit.v", "storage.v")
            observed = ice.command(work, "vvp", "-N", "edit.vvp")
            require(observed.splitlines() == [case.memory, f"PASS samples={case.samples}"], observed)
            behavior = dict(old_oracle=reject, measured=observed.splitlines())
        else:
            behavior = ice.replay(work, case, record)
        record["behavior"] = behavior
        graph = audit(data, live / key, "hx1k", "tq144", pins, SEED, record)
        result[key] = dict(graph=graph, behavior=behavior)
    return result


def gm_replay(out, data, source, live):
    pins = source / "pins.json"
    bench = gm.HERE.parent / "masked_bank_tb.v"
    new = out / "edited.v"
    change(bench, new, "i * 137 + 23;", "(i * 137 + 23) ^ (i == 0);")
    result = {}
    for key in ("original", "edited", "restored"):
        image = live / key / "image.bit"
        record = gm.decode(image, pins, "masked_bank", new if key == "edited" else bench,
                           out / key, probe=True)
        require(record["log"].splitlines()[0] == "PASS samples=4125", record)
        graph = gm.audit(data, image, pins, SEED, record)
        result[key] = dict(graph=graph, behavior=record["log"].splitlines()[0])
        if key == "edited":
            bad = gm.decode(image, pins, "masked_bank", bench, out / "old-reference",
                            reject="RAM word or missing clock at 0", probe=True)
            result[key]["old_oracle"] = bad["log"].splitlines()[0]
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("xumi", type=Path)
    parser.add_argument("family", choices=TARGETS)
    parser.add_argument("data", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    part, package = TARGETS[args.family]
    xumi = args.xumi.resolve(strict=True)
    data = (args.data / f"{part}-{package}").resolve(strict=True)
    out = args.out.resolve()
    out.mkdir()
    source, live = out / "inputs", out / "session"
    live.mkdir()
    base, edit, case = fixture(source, part, package)
    reports = resident(xumi, data, source, base, edit, live)
    implement(xumi, data, source, edit[0], out / "full", SEED, *edit[1:])
    compare(out / "full", live / "edited", reports["edited"])
    with TemporaryDirectory() as tmp:
        moved = Path(tmp) / "input"
        shutil.copytree(source, moved)
        shutil.copyfile(live / "original/checkpoint.json", moved / "moved.json")
        implement(xumi, data, moved, edit[0], out / "resume", SEED, *edit[1:], "--resume", "moved.json")
    restored = json.loads((out / "resume/report.json").read_bytes())
    require(restored["incremental"]["action"] == "reuse", restored["incremental"])
    compare(out / "full", out / "resume", restored)
    decoded = (gm_replay(out, data, source, live) if case is None
               else ice_replay(out, data, source, live, case))
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    ice.write(out / "summary.json", dict(revision=revision, part=part, package=package, seed=SEED,
                                        board="not_run", decoded=decoded,
                                        resume=restored["incremental"],
                                        session={k: v["incremental"] for k, v in reports.items()}))


if __name__ == "__main__":
    main()
