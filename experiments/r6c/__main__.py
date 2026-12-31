"""Verify two cores against the same three DMA programs and independent cycle models."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..r6b.edits.faults import FAULTS, PIPE
from ..stage5.runner import edit
from ..stage7a.runner import invoke
from ..stage7d.measure import digest, version
from . import firmware, system
from .generate import CORES, OUTPUTS, TOP

ARCHIVE = Path(__file__).with_name("results.json")
OLD = ARCHIVE.parents[1]/"r6b/edits/results.json"


def fingerprint(data):
    return sha256(json.dumps(data, separators=(",", ":"), sort_keys=True).encode()).hexdigest()


def summarize(work, case, rows):
    cpu, memory, dma = system.audit(case, rows)
    writes = memory.pop("writes")
    collisions = [n for n, (_, _, pre) in enumerate(rows[1:case.samples], 2)
                  if pre["c_req"] and pre["d_req"]]
    if memory["collisions"] != len(collisions):
        raise ValueError("incorrect arbitration coverage")
    memory.update(contested=collisions, writes=len(writes), writes_sha256=fingerprint(writes))
    return dict(samples=case.samples, scan=len(rows)-case.samples, cpu=cpu, memory=memory, dma=dma,
                vectors_sha256=digest(work/"vectors.jsonl"), manifest_sha256=digest(work/"project.json"),
                firmware_sha256=sha256(firmware.image(case.profile)).hexdigest())


def mutation(work, cmd, case, path, change, sample, key, expected, actual):
    """Keep the first failing output and verify the entire preceding successful prefix."""
    file = work/path
    original = file.read_text()
    file.write_text(edit(original, *change))
    try:
        changed = digest(file)
        proc = invoke(work, cmd, "--sim", "vectors.jsonl", timeout=40)
        marker = f"E_MISMATCH: sample {sample} phase=after signal={key} expected={expected} actual={actual}"
        if proc.returncode != 1 or marker not in proc.stderr or not proc.stderr.startswith(TOP+".xdl:"):
            raise ValueError(f"{path}: missing expected mismatch: {proc.stderr[:300]}")
        prefix = proc.stdout.splitlines()
        if len(prefix) != sample-1:
            raise ValueError(f"{path}: incomplete mutation prefix")
        for n, text in enumerate(prefix, 1):
            _, post, pre = case.rows[n-1]
            if json.loads(text) != dict(sample=n, after=post, before=pre):
                raise ValueError(f"{path}: unexpected earlier difference at {n}")
        return dict(mutated_sha256=changed, signal=key, sample=sample, phase="after",
                    expected=expected, actual=actual, diagnostic=proc.stderr.strip())
    finally:
        file.write_text(original)


def probe(work, compiler, case):
    cmd = [compiler, *case.args]
    old = json.loads(OLD.read_bytes())["local"]
    irq = mutation(work, cmd, case, PIPE, FAULTS["irq"], 379, "local_fetch", 1, 0)
    if irq["mutated_sha256"] != old["mutated_sha256"]:
        raise ValueError("different interrupt cancellation fault from R6b")
    collision = mutation(work, cmd, case, TOP+".xdl",
                         ("drive rd_data = cpu.rd_data", "drive rd_data = shared.rd_data"),
                         4, "rd_data", 8192, 0)
    return dict(irq=irq, shadowed_writeback=collision)


def verify(work, core, profile, *, compiler, rebuild, orc):
    case = system.prepare(work, core, profile, rebuild=rebuild)
    faults = probe(work, compiler, case) if (core, profile) == ("pipe", "race") else {}
    rows = system.simulate(work, compiler, case)
    result = summarize(work, case, rows)
    if orc:
        proc = invoke(work, [orc, *case.args], "--sim", "vectors.jsonl", "--engine", "orc")
        if (proc.returncode != 1 or proc.stdout
                or "E_TARGET: LLVM ORC does not support memory cells" not in proc.stderr):
            raise ValueError(f"unexpected ORC result {proc.stderr[:300]}")
        result["orc_rejection"] = proc.stderr.strip()
    return result, faults


def pair(projects):
    """Compare DMA work without discarding timing-dependent CPU activity."""
    comparisons = {}
    for profile in firmware.PROFILES:
        old, pipe = [projects[f"{name}/{profile}"] for name in ("old", "pipe")]
        a, b = old["memory"], pipe["memory"]
        if (old["firmware_sha256"] != pipe["firmware_sha256"]
                or old["cpu"]["services"] != pipe["cpu"]["services"]
                or old["dma"]["protocol"]["handshakes"] != pipe["dma"]["protocol"]["handshakes"]):
            raise ValueError(f"{profile}: different firmware or DMA traffic")
        equal = a["memory_sha256"] == b["memory_sha256"]
        if equal != (profile != "race") or pipe["cpu"]["killed_by_irq"] != int(profile == "race"):
            raise ValueError(f"{profile}: changed scratch or interrupt coverage")
        comparisons[profile] = dict(equal_ram=equal,
                                    retired_delta=pipe["cpu"]["retired"]-old["cpu"]["retired"],
                                    samples_delta=pipe["samples"]-old["samples"],
                                    scratch_delta=b["scratch"]-a["scratch"])
    return comparisons


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=system.DEFAULT)
    cli.add_argument("--orc", type=Path, help="check the memory rejection in the LLVM build")
    cli.add_argument("--quick", action="store_true", help="use the reviewed firmware images")
    cli.add_argument("--json", type=Path)
    args = cli.parse_args()
    compiler = args.compiler.resolve(strict=True)
    orc = args.orc.resolve(strict=True) if args.orc else None
    tools = dict(xumi=version(compiler, "--version"), xumi_sha256=digest(compiler))
    if orc:
        tools["orc_sha256"] = digest(orc)
    projects, faults = {}, {}
    for core in CORES:
        for profile in firmware.PROFILES:
            with TemporaryDirectory(prefix="xumi-dma-") as tmp:
                record, failures = verify(Path(tmp), core, profile, compiler=compiler,
                                          rebuild=not args.quick, orc=orc)
                name = f"{core}/{profile}"
                projects[name] = record
                faults.update(failures)
                print(name, record["samples"], "cycles,", record["cpu"]["retired"], "retired,",
                      record["memory"]["collisions"], "contested,", record["cpu"]["services"], flush=True)
    report = dict(tools=tools, rebuilt=not args.quick, engine="interpreter",
                  outputs=len(OUTPUTS), bits=sum(OUTPUTS.values()), projects=projects,
                  pairs=pair(projects), mutations=faults)
    if digest(compiler) != tools["xumi_sha256"] or (orc and digest(orc) != tools["orc_sha256"]):
        raise ValueError("compiler changed during replay")
    if args.json:
        if args.json.resolve() in (compiler, orc):
            cli.error("choose a separate results path")
        args.json.parent.mkdir(exist_ok=True, parents=True)
        args.json.write_text(json.dumps(report, indent=2, sort_keys=True)+"\n")


if __name__ == "__main__":
    main()
