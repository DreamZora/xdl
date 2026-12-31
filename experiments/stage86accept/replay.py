"""Compare live overlays, cold V1 builds, the CLI and cached package builds."""

from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import shutil
import subprocess

from xumi_tools.coverage import require
from xumi_tools.project import build, digest, encoded, ProjectError
from . import apply, cases, command, EVEN, HOLDOUT, reference, TIE


FAILURES = {"missing": "E_NAME", "both": "E_NAME", "no_root": "E_IMPORT",
            "ambiguous": "E_LIBRARY"}
# First affected sample and every differing pin (expected, actual) after that edge.
DIFFERENCES = {
    "tie": (2, {"loaded": [1, 2], "owner": [1, 2]}),
    "route": (3, {"line": [1, 0]}),
    "parity": (11, {"line": [1, 0]}),
    "force_a": (2, {"loaded": [2, 1], "owner": [2, 1]}),
    "even_b": (11, {"line": [1, 0]}),
}
EMITS = ["ir", "signature", "sv", "v", "map", "source-graph", "timing"]
BINDINGS = {
    "broker.data": "arb/lib/broker/data.xdl", "broker.priority": "arb/policy/index.xdl",
    "symbols.frame": "tx/format/index.xdl", "symbols.parity": "tx/lib/symbols/parity.xdl",
}


def compare_rows(rows, trace, *, failed=None):
    first = DIFFERENCES[failed][0] if failed else len(rows)
    require(len(trace) == first + 1 and trace[-1] == dict(
        samples=first, checked=0 if failed else first, engine="interpreter", status="ok"),
        ("truncated trace", len(trace), trace[-1:]))
    before = None
    for i, step in enumerate(trace[:-1], 1):
        want = rows[i - 1]["expect"]
        require(step == dict(sample=i, before=before, after=step["after"])
                and step["after"].keys() == want.keys(), (i, step))
        diff = {k: [v, step["after"][k]] for k, v in want.items() if step["after"][k] != v}
        require(diff == (DIFFERENCES[failed][1] if failed and i == first else {}),
                (failed, i, diff, step))
        before = want
    return sha256(json.dumps(trace, sort_keys=True).encode()).hexdigest()


def cold(exe, root, request):
    p = subprocess.run([exe, "--session-v1"], cwd=root, input=json.dumps(request) + "\n",
                       text=True, capture_output=True, timeout=60)
    reply = json.loads(p.stdout)
    require(p.returncode == int(not reply["ok"]) and not p.stderr, p.stderr)
    return reply


def paired(live, exe, root, disk, overlay, request, error=None):
    payload = {**request, "overlays": overlay}
    live.stdin.write(json.dumps(payload) + "\n")
    live.stdin.flush()
    hot = json.loads(live.stdout.readline())
    other = cold(exe, disk, request)
    fresh = cold(exe, root, payload)
    require(fresh == other, "same-path cold overlay and clean on-disk build differ")
    require(hot["ok"] == other["ok"] == (error is None),
            (hot.get("diagnostic"), other.get("diagnostic")))
    if error:
        require(hot == other and hot["diagnostic"]["code"] == error, hot["diagnostic"])
    else:
        require(hot["artifacts"] == other["artifacts"] and hot["trace"] == other["trace"]
                and set(EMITS) == hot["artifacts"].keys(), "cold V1 differs from overlays")
    return hot


def cli(exe, disk, roots, sim, reply):
    args = command(exe, roots)
    proc = subprocess.run([*args, "--sim", sim], cwd=disk, capture_output=True, text=True,
                          timeout=60)
    expected = ""
    if not reply["ok"]:
        d = reply["diagnostic"]
        p = d["primary"]
        expected = (f"{p['file']}:{p['line']}:{p['column']}: {d['code']}: {d['message']} "
                    f"(end column {p['end_column']})\n")
    require(proc.returncode == int(not reply["ok"]) and proc.stderr == expected,
            (proc.returncode, proc.stderr, expected))
    require([json.loads(s) for s in proc.stdout.splitlines()] == reply.get("trace", []),
            "CLI and V1 traces differ")


def concurrent(exe, disk, request, first):
    """Submit the tx package first, retain the compiler's complete program order."""
    jobs = [request,
            dict(request, top="arb/PickCommand.xdl", libs=[], library_roots=["arb/lib"]),
            dict(request, top="tx/SendCommand.xdl", libs=[], library_roots=["tx/lib"])]
    serial = [cold(exe, disk, req) for req in jobs]
    with ThreadPoolExecutor(max_workers=3) as pool:
        pending = [pool.submit(cold, exe, disk, req) for req in reversed(jobs)]
        require(serial == [task.result() for task in reversed(pending)], "concurrent diagnostics")
    linked, arb, tx = [r["diagnostic"] for r in serial]
    require(linked == first and arb["instance"] == "PickCommand.winner.rule"
            and arb["primary"] == first["primary"] and tx["code"] == "E_NAME"
            and tx["instance"] == "SendCommand.packet.parity" and "missing_tx" in tx["message"]
            and tx["primary"] == dict(file=EVEN, line=4, column=22, end_column=32), serial)
    return [arb, tx]


def reject(exe, disk, cache, error, *, update=False):
    lock = disk / "xdl.lock"
    previous = lock.read_bytes()
    pair = []
    for location in (cache, None):
        try:
            build(disk / "xdl.toml", exe, cache=location, locked=not update, write_lock=update)
        except ProjectError as issue:
            require(issue.code == error, (error, issue))
            pair.append((str(issue), issue.context))
        else:
            raise ValueError(f"project missed {error}")
        require(lock.read_bytes() == previous, "failed build replaced lock")
    require(pair[0] == pair[1], "project rejection changed")
    return pair[0][1]


def project(exe, disk, cache, name, artifacts, diagnostic):
    """Check both the old lock and explicit publication, including smoke failures."""
    changed = name not in ("initial", "disabled")
    info = {}
    if changed:
        old = FAILURES.get(name) if name in ("no_root", "ambiguous") else "E_LOCK"
        info["locked"] = old
        stale = reject(exe, disk, cache, old)
        if old == "E_LOCK":
            info["changed"] = stale["changed"]
    if diagnostic:
        error = diagnostic["code"]
        result = reject(exe, disk, cache, error, update=True)
        if error == "E_NAME":
            d = result["diagnostic"]
            require(result["unit"] == "arb" and d["instance"] == "PickCommand.winner.rule"
                    and d["primary"] == dict(diagnostic["primary"], file="policy/ResolveTie.xdl"), d)
            info["instance"] = d["instance"]
        if error == "E_MISMATCH":
            require(result["diagnostic"] == diagnostic and result["test"] == "smoke", result)
        return dict(info, write_lock=error)

    hot = build(disk / "xdl.toml", exe, cache=cache, locked=not changed, write_lock=changed)
    other = build(disk / "xdl.toml", exe, locked=True)
    states = {k: v.pop("state") for k, v in hot.report["units"].items()}
    require(set(states) == {"arb", "tx", "@root"}
            and set(states.values()) <= {"rebuilt", "reused"}, states)
    rebuilt = [k for k, state in states.items() if state == "rebuilt"]
    for unit in other.report["units"].values():
        require(unit.pop("state") == "rebuilt", "cold build unexpectedly reused a unit")
    graph = artifacts["source-graph"]["bindings"]
    require(hot == other and all(artifacts[k] == v for k, v in hot.artifacts.items())
            and hot.report["libraries"] == BINDINGS
            and hot.report["bindings"] == sorted(graph, key=lambda r: (r["source"], r["key"]))
            and hot.report["units"]["@root"]["traces"]["smoke"]["checked"] == 28,
            f"{name} project artifacts or imports")
    return dict(info, lock=digest(disk / "xdl.lock"), rebuilt=rebuilt,
                build=sha256(encoded(hot.report)).hexdigest())


def exercise(live, exe, root, disk, cache, name, changes, rows):
    """The live process never sees the changed sources on disk."""
    encode = reference().encode
    if disk.exists():
        shutil.rmtree(disk)
    shutil.copytree(HOLDOUT / "project", disk)
    apply(disk, changes)
    overlay = {str(root / path): text for path, text in changes.items() if path.endswith(".xdl")}
    roots = ["arb/lib", "tx/lib"]
    if name == "no_root":
        roots.remove("tx/lib")
    if name == "ambiguous":
        roots.append("tx/extra")
    request = dict(version=1, top="SerialPort.xdl", libs=["arb/PickCommand.xdl", "tx/SendCommand.xdl"],
                   libraries={k: p for k, p in BINDINGS.items() if "/lib/" not in p},
                   library_roots=roots, emit=EMITS, sim="trace.jsonl")
    error = FAILURES.get(name)
    report = {}
    if name in DIFFERENCES:
        # Run without expectations first to see every pin at the first divergence.
        sample, pins = DIFFERENCES[name]
        raw = encode(dict(inputs=r["inputs"]) for r in rows[:sample])
        for folder in (root, disk):
            (folder / "trace.jsonl").write_text(raw)
        reply = paired(live, exe, root, disk, overlay, request)
        cli(exe, disk, roots, request["sim"], reply)
        compare_rows(rows, reply["trace"], failed=name)
        report.update(rebuilt=reply["rebuilt"], affected=pins)
        error = "E_MISMATCH"

    # Give both entry points identical stimulus paths, including diagnostic spans.
    (root / "smoke.jsonl").write_bytes((disk / "smoke.jsonl").read_bytes())
    if error:
        request["sim"] = "smoke.jsonl"
    else:
        raw = encode(rows)
        for folder in (root, disk):
            (folder / request["sim"]).write_text(raw)
    result = paired(live, exe, root, disk, overlay, request, error)
    cli(exe, disk, roots, request["sim"], result)
    if error:
        issue = result["diagnostic"]
        report["diagnostic"] = issue
        if name in DIFFERENCES:
            first = next(iter(pins))
            want, got = pins[first]
            require(issue["event"] == dict(index=sample, phase="after", signal=first,
                    expected=want, actual=got, inputs=rows[sample - 1]["inputs"], kind="sample")
                    and result["trace"] == reply["trace"][:-2], issue)
        elif error == "E_NAME":
            require(issue["instance"] == "SerialPort.pick.winner.rule"
                    and issue["primary"] == dict(file=TIE, line=2, column=27, end_column=34),
                    issue)
            if name == "both":
                report["concurrent"] = concurrent(exe, disk, request, issue)
        else:
            require(issue["primary"] == dict(file="tx/format/Encode.xdl", line=1,
                                             column=8, end_column=22), issue)
    else:
        report.update(rebuilt=result["rebuilt"], reused_plan=result["plan_reused"],
                      trace=compare_rows(rows, result["trace"]), samples=len(rows),
                      artifacts={k: sha256(encoded(v)).hexdigest()
                                 for k, v in result["artifacts"].items()})
    report["project"] = project(exe, disk, cache, name, result.get("artifacts"),
                                result.get("diagnostic"))
    return report


def run(exe, work):
    vectors = reference().vectors
    root = shutil.copytree(HOLDOUT / "project", work / "live")
    (root / "tx/extra").mkdir()
    disk, cache = work / "disk", work / "cache"
    rows = {k: list(vectors(k)) for k in ("initial", "modified", "disabled")}
    original, modified = cases(root, False), cases(root, True)
    edits = original | modified
    history = {}
    with subprocess.Popen([exe, "--session-v1"], cwd=root, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as live:
        def step(name, changes, mode):
            return exercise(live, exe, root, disk, cache, name, changes, rows[mode])

        baseline = step("initial", {}, "initial")
        for name, overlay in edits.items():
            mode = "modified" if name in modified else "initial"
            entry = step(name, overlay, mode)
            if name == "modified":
                updated = (disk / "xdl.lock").read_text()
                compatible = step("disabled", overlay | {"xdl.lock": updated}, "disabled")
                require(compatible["trace"] == baseline["trace"]
                        and compatible["artifacts"] == entry["artifacts"]
                        and compatible["project"]["build"] == entry["project"]["build"]
                        and not compatible["project"]["rebuilt"], "compatibility mismatch")
            elif name in modified:
                # The original lock catches the interface change first. Also check
                # the faulty leaf in isolation against the published service lock.
                (disk / "xdl.lock").write_text(updated)
                changed = reject(exe, disk, cache, "E_LOCK")["changed"]
                want = TIE if name == "force_a" else "tx/format/Encode.xdl"
                require(changed == ["packages", want.split("/")[0], "sha256", want], changed)
                failure = reject(exe, disk, cache, "E_MISMATCH", update=True)
                require(failure["diagnostic"] == entry["diagnostic"], name)
                entry["project"]["changed_from_modified"] = changed
            restored = step("initial", {}, "initial")
            require(restored["trace"] == baseline["trace"]
                    and restored["artifacts"] == baseline["artifacts"]
                    and restored["project"] == dict(baseline["project"], rebuilt=[]),
                    f"{name} restoration")
            history[name] = dict(entry, restore_definitions=restored["rebuilt"],
                                 restore_reused_plan=restored["reused_plan"])
        live.stdin.close()
        require(live.wait(timeout=10) == 1 and not live.stderr.read(), "unexpected V1 status")
    for path in (HOLDOUT / "project").rglob("*"):
        if path.is_file():
            rel = path.relative_to(HOLDOUT / "project")
            for folder in (root, disk):
                require(path.read_bytes() == (folder / rel).read_bytes(), f"unexpected write {rel}")
    return dict(initial=baseline, order=list(history), edits=history, disabled=compatible)
