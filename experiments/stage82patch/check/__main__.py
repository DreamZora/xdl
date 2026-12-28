"""Replay one phase or both. Never modify author files, even on failed acceptance."""
import argparse
import json
from pathlib import Path
from shutil import copyfile, which

from ..oracle import fingerprint, replay, report
from . import HERE, FILES, SEAL, digest, implicit, interpret, require, stimuli, write


def sources(phase):
    path = HERE.parent/phase
    require(set(x.name for x in path.glob("*.xdl")) == set(FILES), f"{phase}: expected {FILES}")
    return {name: digest(path/name) for name in FILES}


def phase_check(phase, exe, orc, out, short):
    original = sources(phase)
    modified = phase == "modified"
    result = dict(sources=original, modes={})
    for mode in ("normal", "post-off") if modified else ("normal",):
        rows, counts = replay(modified, force_old=mode == "post-off")
        work = out/phase/mode
        work.mkdir(parents=True)
        for name in FILES:
            copyfile(HERE.parent/phase/name, work/name)
        stimuli(work, rows)
        first = interpret(work, exe, modified, rows)
        require(first is None, (work, "interpreter", first))
        optional = implicit(work, exe, orc, rows)
        record = dict(trace=fingerprint(rows), cycles=len(rows), events=len(rows)*3, counts=counts,
                      events_sha256=digest(work/"events.stdout"), **optional)
        if not short:
            from .hardware import hardware
            record["hardware"] = hardware(work, exe, modified, rows)
        record["observations"] = {p.stem: json.loads(p.read_bytes()) for p in work.glob("*.profile")}
        result["modes"][mode] = record
        write(work/"summary.json", record)
        print(phase, mode, len(rows), "cycles checked", flush=True)
    require(sources(phase) == original, f"{phase}: submission changed")
    return result


def stable(data):
    doc = json.loads(json.dumps(data))
    for program in ("compiler", "orc"):
        doc["identity"].pop(program, None)
    for phase in doc["phases"].values():
        for mode in phase["modes"].values():
            for observation in mode["observations"].values():
                del observation["peak_kib"], observation["ns"]
    return doc


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--orc", type=Path, help="only test explicit memory refusal")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--phase", choices=("initial", "modified", "both"), default="both")
    parser.add_argument("--interpreter-only", action="store_true")
    parser.add_argument("--faults", action="store_true", help="inject source faults and restore")
    parser.add_argument("--compare", action="store_true", help="compare full replay with archive")
    args = parser.parse_args()
    exe = args.compiler.resolve(strict=True)
    orc = args.orc.resolve(strict=True) if args.orc else None
    seal = HERE.parent/"expected.json"
    refs = report()
    require(digest(seal) == SEAL and refs == json.loads(seal.read_bytes()), "changed independent baseline")
    require(not (args.interpreter_only and args.faults), "--faults requires hardware replay")
    if args.compare:
        require(orc and args.faults and args.phase == "both", "--compare requires --orc --faults and both phases")
    out = args.out.resolve()
    out.mkdir(parents=True)
    tools = {"compiler": exe, "reference": seal}
    if orc:
        tools.update(orc=orc)
    if not args.interpreter_only:
        tools.update({k: Path(which(k)) for k in ("iverilog", "vvp", "yosys")})
    identity = {k: digest(v) for k, v in tools.items()}
    write(out/"inputs.json", identity)
    phases = ("initial", "modified") if args.phase == "both" else (args.phase,)
    data = {phase: phase_check(phase, exe, orc, out, args.interpreter_only) for phase in phases}
    if args.faults:
        from .faults import exercise
        for phase, record in data.items():
            changed = phase == "modified"
            ref = refs["modified" if changed else "original"]["first"]
            record["faults"] = exercise(out/phase/"normal", exe, changed, ref)
    require(identity == {k: digest(v) for k, v in tools.items()}, "input changed")
    for phase, record in data.items():
        require(record["sources"] == sources(phase), f"{phase} changed during replay")
    result = dict(identity=identity, short=args.interpreter_only, phases=data)
    write(out/"results.json", result)
    if args.compare:
        archived = json.loads((HERE/"results.json").read_bytes())
        require(stable(archived) == stable(result), "archive differs beyond compiler identities and timings")
        print("archive agrees", identity)


if __name__ == "__main__":
    main()
