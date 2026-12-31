"""Replay DMA firmware changes, two core swaps and recovery in one V1 session."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ...conv.edits.session import session
from ...r5.edits import fingerprint
from ...r5.edits.checks import verify
from ...stage7d.long_session import apply
from ...stage7d.measure import digest, version
from . import ORDER, SHARED, expected, mutate, shape, workload
from .session import delivery, paired, trace_hash


def run(work, compiler, warm):
    previous, prior = {}, None
    projects, steps, faults, counts = {}, [], {}, {}
    for index, name in enumerate(ORDER):
        case, files, evidence = workload(name)
        command = [compiler, *case.args]
        current = name.replace("/", "-")
        restored = name in projects
        changed = expected(files, previous, case.graph)
        apply(work, previous, files)
        wanted = trace_hash(case.rows)

        def replay(inputs, changes):
            return paired(work, compiler, warm, case, inputs, wanted=wanted, changed=changes)

        outputs, hashes = replay(files, changed)
        record = evidence | dict(images=outputs["map"]["images"], trace_sha256=wanted, outputs=hashes)
        if projects.setdefault(name, record) != record:
            raise ValueError(f"{name}: rollback failed")
        if case.core not in counts:
            counts[case.core] = shape(work, command, case, outputs)
        delivery(work, command, current, outputs, prior, restored)
        steps.append(dict(project=name, restored=restored, rebuilt=sorted(changed),
                          reused=len(case.graph)-len(changed)))

        # Retry both static errors after all intervening edits. The original
        # working plan must still be reusable after either failure.
        if index in (0, len(ORDER)-1):
            for fault in ("width", "image"):
                broken = mutate(files, fault)
                apply(work, files, broken)
                info = paired(work, compiler, warm, case, broken, fault=fault)
                if info != faults.setdefault(fault, info):
                    raise ValueError(f"{fault}: changed diagnostic on return")
                apply(work, broken, files)
            if replay(files, set())[1] != hashes:
                raise ValueError("static errors polluted the cached plan")

        if not restored:
            fault = "retry" if case.profile == "retry" else "priority"
            broken = mutate(files, fault)
            changed = expected(broken, files, case.graph)
            apply(work, files, broken)
            if case.profile == "quiet":
                # No simultaneous CPU/DMA demand, so reversing priority is
                # invisible here. Make sure this was a real hardware change.
                _, altered = replay(broken, changed)
                if any(altered[k] == hashes[k] for k in hashes):
                    raise ValueError("expected new hardware with unchanged observations")
                info = dict(observed=False, sv_sha256=altered["sv"])
            else:
                info = paired(work, compiler, warm, case, broken, fault=fault) | dict(observed=True)
            faults[name] = info | dict(edit=fault, mutated_sha256=fingerprint(broken[SHARED]),
                                       repair_rebuilt=sorted(changed))
            verify(work, command, current, error=("E_STALE_MAP", f'changed input "{SHARED}"'))
            apply(work, broken, files)
            if replay(files, changed)[1] != hashes:
                raise ValueError(f"{name}: changed outputs after repair")
        print(name, "restored" if restored else "built", len(steps[-1]["rebuilt"]),
              "rebuilt", flush=True)
        previous, prior = files, current
    return dict(projects=projects, steps=steps, faults=faults, counts=counts)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    cli.add_argument("--json", type=Path)
    args = cli.parse_args()
    compiler = args.compiler.resolve(strict=True)
    with TemporaryDirectory(prefix="xumi-r6c-edits-") as tmp:
        work = Path(tmp)
        with session(work, compiler, errors=True) as warm:
            report = run(work, compiler, warm)
    if args.json:
        report["tools"] = dict(xumi=version(compiler, "--version"), xumi_sha256=digest(compiler))
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(report, indent=2, sort_keys=True)+"\n")


if __name__ == "__main__":
    main()
