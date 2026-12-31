"""Replay N3 with reset, then replace every subsequent reset with a task clear."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ...conv import audit, oracle, project, runner
from ...stage5.runner import edit
from ...stage7d.measure import digest, version
from . import EXAMPLE, LICENSE, command

FAULTS = {
    "stale_commit": ("ReConv", "next settled = clear ? 0 : core.done", "next settled = core.done",
                     21, "commit", 1),
    "busy_queue": ("ReConv", "clear = clear, valid_in", "clear = 0, valid_in",
                   21, "rd_mask", 15),
    "blocked_output": ("ReConv", "clear = clear, publish", "clear = 0, publish",
                       146, "valid_out", 1),
    "old_completion": ("Writeback", "next complete = clear ? 0 : ", "next complete = ",
                       2382, "finished", 1),
}


def stress(previous):
    """Cancel at apparent handshakes. Include two consecutive clear edges."""
    case = oracle.fixtures()[0]
    state = oracle.Schedule(case)
    power = dict(rst=1, valid_in=0, a_in=0, b_in=0, ready_out=0)
    rows = [dict(inputs=power, before=previous, after=state.observe(power))]
    for boundary in ("launch", "publish", "last", None):
        if boundary:
            for step in oracle.layer(state, stalled=False):
                rows.append(step)
                if step["after"][boundary]:
                    break
            else:
                raise ValueError(f"missing {boundary} boundary")
        pins = dict(power, valid_in=1, ready_out=1, a_in=0xdeadbeef, b_in=0xa55a5aa5)
        before = state.observe(pins)
        state = oracle.Schedule(case)
        rows.append(dict(inputs=pins, before=before, after=state.observe(pins)))
    return rows


def clear_rows(original):
    return [dict(row, inputs=dict(row["inputs"], rst=int(i == 0),
                                  clear=int(i > 0 and row["inputs"]["rst"])))
            for i, row in enumerate(original)]


def replay(work, cmd, rows):
    observed, first = runner.simulate(work, cmd, rows)
    if first:
        raise ValueError(f"{cmd[1]}: {first}")
    return observed


def faults(binary, rows):
    results = {}
    for name, (unit, old, new, sample, key, value) in FAULTS.items():
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            cmd = command(work, binary)
            path = work / (unit+".xdl")
            text = path.read_text()
            path.write_text(edit(text, old, new))
            _, first = runner.simulate(work, cmd, rows[:sample])
            expected = dict(sample=sample, phase="after", pin=key, expected=0, actual=value, tag=0)
            if first != expected:
                raise ValueError(f"{name}: expected {expected}, got {first}")
            results[name] = dict(first, file=path.name, line=text[:text.index(old)].count("\n")+1)
    return results


def run(binary, quick):
    original, sections = oracle.corpus()
    length = len(original)
    original += stress(original[-1]["after"])
    rows = clear_rows(original)
    compiler = digest(binary)
    with TemporaryDirectory() as td:
        work = Path(td)
        baseline = replay(work, project.materialize(work, binary), original)
    with TemporaryDirectory() as td:
        work = Path(td)
        cmd = command(work, binary)
        observed = replay(work, cmd, rows)
        if clear_rows(baseline) != observed:
            raise ValueError("clear differs from a real Conv reset")
        sources = {p.name: digest(p) for p in sorted(work.iterdir()) if p.suffix == ".xdl"}
        runs = [audit.transfers(case, baseline[i:j], cancel) for case, i, j, cancel in sections]
        info = dict(compiler_sha256=compiler, xumi=version(binary, "--version"), sources=sources,
                    license_sha256=digest(work / LICENSE.name), samples=length, extra=len(rows)-length,
                    runs=runs, faults=faults(binary, rows), baseline_sha256=audit.digest(baseline),
                    restarted_sha256=audit.digest(observed))
        print(f"{length} N3 edges + {info['extra']} cancellation edges, {len(FAULTS)} faults PASS",
              flush=True)
        if not quick:
            info["events"] = runner.events(work, cmd, rows)
    if not quick:
        from .hardware import verify
        info["hardware"] = verify(binary, rows)
    if digest(binary) != compiler or digest(EXAMPLE) != sources[EXAMPLE.name]:
        raise ValueError("compiler or top source changed during replay")
    return info


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--quick", action="store_true", help="interpreter samples and fault probes")
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    binary = args.compiler.resolve(strict=True)
    report = run(binary, args.quick)
    if args.json:
        if args.json.resolve() == binary:
            parser.error("choose a separate report file")
        args.json.parent.mkdir(exist_ok=True, parents=True)
        args.json.write_text(json.dumps(report, indent=2, sort_keys=True)+"\n")


if __name__ == "__main__":
    main()
