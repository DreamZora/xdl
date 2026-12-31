"""Compare 54 with 55, then measure the extra work of each optional input."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from xumi_tools.extensions import resolve
from ..stage54perf.__main__ import ROUNDS, host, save, summarize
from ..stage54perf.fixture import LIBS, PACKAGES, line, require, sources
from ..stage54perf.probe import BASE, ENV, REPLAY, observations, session

GROUPS = {"plain": ("old", "new"), "package": ("exact", "native"), "verify": ("native", "locked")}


def inputs(work):
    sources(work, True)
    lock = resolve(PACKAGES[:1], base=work).lock()
    (work / "lock.json").write_text(json.dumps(lock, sort_keys=True, indent=2) + "\n")
    native = ["--extension", PACKAGES[0]]
    return {"exact": [s for k, v in LIBS.items() for s in ("--library", f"{k}={work/v}")],
            "native": native, "locked": [*native, "--extension-lock", "lock.json"]}


def launch(compiler, cwd, args):
    command = [compiler, "Product.xum", *args]
    cost, witness = {}, {}
    for key, mode in (("sv", ["--emit", "sv"]), ("short", ["--sim", "base.jsonl"]),
                      ("replay", ["--sim", "long.jsonl"])):
        start = perf_counter_ns()
        with subprocess.Popen([*command, *mode], cwd=cwd, env=ENV, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE) as process:
            raw = b""
            if key == "short":
                raw = process.stdout.readline()
                cost["first"] = perf_counter_ns() - start
                raw += process.stdout.readline() + process.stdout.readline()
                cost["nonzero"] = perf_counter_ns() - start
            raw += process.stdout.read()
            # Measure through stdout EOF. Polling in wait(timeout=...) may add
            # a scheduler sleep after the last result has already arrived.
            cost[key] = perf_counter_ns() - start
            status = process.wait(timeout=10)
            err = process.stderr.read()
        require(status == 0 and raw and not err, (mode, raw[:120], err[:300]))
        if key == "sv":
            require(b"module Product(" in raw, "wrong SV")
        else:
            require(observations([json.loads(row) for row in raw.splitlines()],
                                 BASE if key == "short" else REPLAY), f"wrong {key}")
        witness[key] = sha256(raw).hexdigest()
    return cost, witness


def warm(compiler, work, native):
    """A warm pair removes the CLI process startup, checking reuse and output bytes."""
    env = dict(extensions=PACKAGES[:1]) if native else dict(libraries={k:str(work/v) for k,v in LIBS.items()})
    request = line(dict(version=1, top="Product.xum", emit=["sv"], **env))
    with subprocess.Popen([compiler, "--session-v1"], cwd=work, env=ENV, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
        def read():
            proc.stdin.write(request)
            proc.stdin.flush()
            return proc.stdout.readline()
        first = json.loads(read())
        require(first["ok"] and len(first["rebuilt"]) == 3, "invalid cold V1 request")
        expected = read()
        loaded = json.loads(expected)
        require(loaded["ok"] and len(loaded["reused"]) == 3 and not loaded["rebuilt"]
                and first["artifacts"] == loaded["artifacts"], "missing V1 reuse")
        start = perf_counter_ns()
        replies = [read() for _ in range(8)]
        elapsed = (perf_counter_ns() - start) // 8
        proc.stdin.close()
        require(proc.wait(timeout=10) == 0 and not proc.stderr.read()
                and not proc.stdout.read() and all(r == expected for r in replies), "warm response drift")
    return elapsed, sha256(loaded["artifacts"]["sv"].encode()).hexdigest()


def measure(old, new, cpu, rounds):
    os.sched_setaffinity(0, {cpu})
    meta = host(cpu)
    rows, proof = [], {}
    binaries = dict(old=old, new=new)
    identity = {k:dict(sha256=sha256(p.read_bytes()).hexdigest(), size=p.stat().st_size)
                for k,p in binaries.items()}
    with TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        plain, multi = root / "plain", root / "multi"
        plain.mkdir()
        multi.mkdir()
        leaf = sources(plain, False)
        args = inputs(multi)
        hashes = {str(p.relative_to(root)):sha256(p.read_bytes()).hexdigest()
                  for p in sorted(root.rglob("*")) if p.is_file()}
        for i in range(-1, rounds):
            names = list(GROUPS)
            pos = i % len(names)
            for name in names[pos:] + names[:pos]:
                order = "ba" if i % 2 else "ab"
                row = dict(group=name, round=i, order=order)
                for side in order:
                    mode = GROUPS[name][side == "b"]
                    if name == "plain":
                        cost, witness = session(binaries[mode], plain, mode="plain", leaf=leaf)
                    else:
                        cost, witness = launch(new, multi, args[mode])
                        if name == "package":
                            cost["warm_sv"], h = warm(new, multi, mode == "native")
                            require(h == witness["sv"], "SV changed in V1")
                    require(proof.setdefault(name, witness) == witness, (name, i, side, witness))
                    row[side] = cost
                if i >= 0:
                    rows.append(row)
        require(proof["package"] == proof["verify"], "different verification output")
    for k, path in binaries.items():
        require(identity[k]["sha256"] == sha256(path.read_bytes()).hexdigest(), "compiler changed")
    meta["load_end"] = os.getloadavg()
    return dict(host=meta, compilers=identity, inputs=hashes, proof=proof, rows=rows, summary=summarize(rows))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("old", "compiler", "out"):
        cli.add_argument("--" + name, type=Path, required=True)
    cli.add_argument("--cpu", type=int, default=min(os.sched_getaffinity(0)))
    cli.add_argument("--rounds", type=int, default=ROUNDS)
    args = cli.parse_args()
    require(args.rounds > 0 and args.rounds % 2 == 0, "expected an even number of pairs")
    report = measure(args.old.resolve(), args.compiler.resolve(), args.cpu, args.rounds)
    save(args.out, report)
    for group, stats in report["summary"].items():
        for key, result in stats.items():
            print(group, key, result)


if __name__ == "__main__":
    main()
