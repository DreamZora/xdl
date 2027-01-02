"""Exercise native HyperBus and an isolated Verilog export against an independent memory receiver."""
from argparse import ArgumentParser
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from experiments.evidence_output import save_report
from experiments.stage133bind.sandbox import isolate
from experiments.stage194.targets.common import check
from .binding import review
from .pins import harness
from .trace import cases

HERE = Path(__file__).resolve().parent


def invoke(*args, status=0, cwd=None):
    result = subprocess.run(args, text=True, capture_output=True, cwd=cwd, timeout=60)
    if result.returncode != status:
        raise ValueError((args, result.returncode, result.stdout[-500:], result.stderr[-500:]))
    return result


def simulate(exe, work):
    count, stimuli = cases()
    save_report(work/"check.jsonl", stimuli)
    source = HERE/"hyperbus.xum"
    shutil.copy(source, work)
    args = ["--sim", "check.jsonl"]
    edit = source.read_text()
    check("half-word site", edit.count("cat(first, dq_i)"), 1)
    save_report(work/"swapped.xum", edit.replace("cat(first, dq_i)", "cat(dq_i, first)"))
    failed = invoke(*exe, "swapped.xum", *args, status=1)
    fault = "sample 213 phase=after signal=rdata"
    if "E_MISMATCH" not in failed.stderr or fault not in failed.stderr:
        raise ValueError(failed.stderr)
    rows = invoke(*exe, "hyperbus.xum", *args).stdout.splitlines()
    result = json.loads(rows[-1])
    check("response count", len(rows), count+1)
    check("trace", result, dict(engine="interpreter", status="ok", samples=count, checked=count))
    output = [json.loads(row)["after"] for row in rows[:-1]]
    check("transfer completions", sum(row["done"] for row in output), 36)
    check("error completions", sum(row["error"] for row in output), 3)
    check("read after faults", [row["rdata"] for row in output if row["done"]][-1], 0xa17f9052)
    invoke(*exe, "hyperbus.xum", "--emit", "v", "--map", "-o", "core.v")
    verified = json.loads(invoke(*exe, "hyperbus.xum", "--verify-map", "core.v.map.json",
                                 "--verify-v", "core.v").stdout)
    check("map and RTL", verified["verified"], ["map", "v"])
    invoke(*exe, "swapped.xum", "--emit", "v", "-o", "swapped.v")
    return dict(trace=result, completions=36, rejected_transfers=3,
                swapped=failed.stderr.strip(), verified=verified["verified"])


def wires(work, pins):
    failures = {}
    for name, diagnostic in (("missing_ck_n", "CK# complement"), ("dq_swap", "CA byte 3"),
                             ("rwds_swap", "RWDS byte mask"), ("contention", "RWDS owner"),
                             ("halfwords", "read payload"), ("restored", None)):
        folder = work/name
        folder.mkdir()
        save_report(folder/"pins.vh", harness(pins, name))
        rtl = "swapped.v" if name == "halfwords" else "core.v"
        invoke("iverilog", "-g2012", "-s", "tb", "-o", "tb", HERE/"wire.sv", work/rtl, cwd=folder)
        lines = invoke("vvp", "tb", cwd=folder, status=1 if diagnostic else 0).stdout.splitlines()
        if diagnostic:
            if not lines or diagnostic not in lines[0]:
                raise ValueError((name, lines))
            failures[name] = lines[0]
        else:
            check(name, lines, ["PASS hyperbus x16 4 transfers"])
    return dict(transfers=4, rejected=failures, restored=True)


def main():
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("xumi", type=Path)
    cli.add_argument("out", type=Path)
    args = cli.parse_args()
    args.out.mkdir()
    report = dict(checkout=invoke("git", "rev-parse", "HEAD").stdout.strip(),
                  compiler=invoke(args.xumi, "--version").stdout.strip(),
                  iverilog=invoke("iverilog", "-V").stdout.splitlines()[0],
                  board_test="not_run", efinity="not_run", sta="not_run", native_image="not_run")
    try:
        report["connections"] = review()
        with TemporaryDirectory(prefix="ti60-hyperbus-") as tmp:
            work = Path(tmp)
            report["native"] = simulate([*isolate(args.xumi, work), "/xumi"], work)
            report["wire"] = wires(work, report["connections"]["pins"])
            for path in ("core.v", "core.v.map.json", "restored/pins.vh"):
                shutil.copy(work/path, args.out)
    except Exception as exc:
        report["failure"] = str(exc)[-1200:]
        raise
    finally:
        save_report(args.out/"report.json", json.dumps(report, indent=2)+"\n")
    print("Ti60: 22 board roles, 36 completions and 4 pin-level transfers checked")


if __name__ == "__main__":
    main()
