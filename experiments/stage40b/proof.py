"""Bounded reset and cancellation checks on the exact replayed RTLIL outputs."""
import argparse
from pathlib import Path
import shutil

from xumi_tools.project import digest, encoded
from ..stage30c.measure import load, run
from . import HERE, require

FAULT = {"quiet": "cancel", "first": "tag", "held": "stall"}


def script(fmt, lag, trigger, claim, broken):
    other = "rst" if trigger == "cancel" else "cancel"
    if claim == "quiet":
        steps = lag+2
        constraints = f"-set-at 1 {trigger} 1 -set-at 1 {other} 0"
        expected = {"present": 0, "nonempty": 0, "tag_out": 0, "grant": 0, "multiple": 0, "buffered": 0}
    else:
        held = int(claim == "held")
        steps = lag+3+held
        high, tag = "65'h10000000000000000", "16'h5a3c"
        constraints = (f"-set rst 0 -set cancel 0 -set-at 1 {trigger} 1 -set-at 2 offer 1 "
                       f"-set-at 2 req {high} -set-at 2 tag_in {tag} -prove-skip {steps-1}")
        if held:
            constraints += f" -set-at {lag+3} ready_out 0"
        expected = {"present": 1, "nonempty": 1, "tag_out": tag, "grant": high, "multiple": 0, "buffered": held}
    prove = " ".join(f"-prove {name} {value}" for name, value in expected.items())
    mode = "-falsify -show-inputs -show-outputs" if broken else "-verify"
    return (f"read_rtlil dut.{fmt}\nprep -top Dispatch -flatten\n"
            f"sat -seq {steps} {constraints} {prove} -timeout 30 {mode}\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="directory printed by experiments.stage40b")
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    report = load(args.root/"results.json")
    require(digest(Path(shutil.which("yosys"))) == report["tools"]["yosys"],
            "different Yosys executable")
    proofs = {}
    for name, row in report["cases"].items():
        work = args.root/name
        fault = name.split("-")[1]
        broken = fault != "normal"
        for fmt in ("rtlil", "gates"):
            require(digest(work/f"dut.{fmt}") == row["hardware"][fmt]["source"], "unverified direct netlist")
            for trigger in ("cancel", "rst"):
                for claim, mutation in FAULT.items():
                    if broken and (trigger != "cancel" or mutation != fault):
                        continue
                    key = f"{name}-{fmt}-{trigger}-{claim}"
                    path = work/f"{key}.ys"
                    path.write_text(script(fmt, row["lag"], trigger, claim, broken))
                    log = run(work, "yosys", "-Q", "-T", "-s", path.name)
                    (work/f"{key}.log").write_text(log)
                    result = "model found: FAIL!" if broken else "no model found: SUCCESS!"
                    require(f"SAT proof finished - {result}" in log, f"unexpected proof {key}")
                    proofs[key] = dict(script=digest(path), witness=broken)
    require(len(proofs) == 36 and sum(p["witness"] for p in proofs.values()) == 12, "incomplete proofs")
    (args.root/"proofs.json").write_bytes(encoded(proofs))
    if args.compare:
        require(proofs == load(HERE/"proofs.json"), "different checks or results")
    print("24 bounded checks passed, 12 corruptions produced witnesses")


if __name__ == "__main__":
    main()
