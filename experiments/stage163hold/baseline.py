"""Check the independent per-fault predictions without using mutation reports."""
from argparse import ArgumentParser
import json
from pathlib import Path
from subprocess import run
from tempfile import TemporaryDirectory

from experiments.stage96.runner import equal
from experiments.stage124.hold.checks import hardware
from .oracle import CASES, FIRST, HERE, TESTS, observations, text, transitions, variants

TOP = ["pending.xdl", "--lib", "flag_bank.xdl"]


def check(exe, work, args, code=0):
    p = run([exe, *args], cwd=work, text=True, capture_output=True, timeout=30)
    equal(p.returncode, code, [args, p.stderr[:400]])
    return p.stderr if code else p.stdout


def baseline(exe, jit=None, synth=False):
    for key, (w, stimuli) in TESTS.items():
        equal((HERE / f"{key}.jsonl").read_text(), text(observations(w, stimuli)), key)
    wide = json.loads((HERE / "wide.json").read_text())
    equal(wide["mutants"], [m for m in CASES if m["name"] == "bit_four"], "same W=5 fault")
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        sweep = work / "sweep.jsonl"
        sweep.write_text(text(observations(3, transitions())))
        for name, files in variants():
            for filename, body in files.items():
                (work / filename).write_text(body)
            for key, (w, stimuli) in TESTS.items():
                args = [*TOP, "-P", f"W={w}", "--sim", HERE / f"{key}.jsonl"]
                mismatch = FIRST.get(name, {}).get(key)
                out = check(exe, work, args, int(mismatch is not None))
                if mismatch:
                    i, want, got = mismatch
                    message = f"E_MISMATCH: sample {i} phase=after signal=flags expected={want} actual={got}"
                    equal(message in out, True, [name, key, out])
                else:
                    equal(json.loads(out.splitlines()[-1])["checked"], len(stimuli), [name, key])
            wire = check(exe, work, ["wiring", "check", HERE / "wiring.json", *TOP],
                         int(name == "reroute"))
            equal("E_WIRING" in wire, name == "reroute", name)
            diff = json.loads(check(exe, work, ["diff", HERE / "pending.xdl", "pending.xdl",
                              "--json", "--old", "--lib", HERE / "flag_bank.xdl",
                              "--new", "--lib", "flag_bank.xdl"]))
            bits = diff["new"]["metrics"]["register_bits"]
            equal(bits, 6 if name == "duplicate" else 3, name)
            print(name, "bits", bits, "first", FIRST.get(name, {}))
            if name not in FIRST or name == "bit_four":
                for engine, binary in [("interpreter", exe), ("orc", jit)]:
                    if binary:
                        out = check(binary, work, [*TOP, "--engine", engine, "--sim", sweep])
                        info = json.loads(out.splitlines()[-1])
                        equal((info["checked"], info["engine"]), (32769, engine), name)
            if synth and name in ("original", "commute", "duplicate"):
                for w, stimuli in ((3, TESTS["short"][1] + TESTS["separate"][1]),
                                   (5, TESTS["wide"][1])):
                    req = dict(top=TOP[0], libs=[TOP[-1]], params={"W": w})
                    result = hardware(work, exe, req,
                                      dict(rst=1, update=1, raised=w, spare=w, keep=w),
                                      dict(flags=w, monitor=w), list(observations(w, stimuli)), w)
                    print(name, w, result)


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("exe", type=Path)
    parser.add_argument("--jit", type=Path)
    parser.add_argument("--synth", action="store_true")
    args = parser.parse_args()
    baseline(args.exe.resolve(), args.jit and args.jit.resolve(), args.synth)
