"""Challenge both locks and the public process supervisor without changing a user's files."""
from contextlib import contextmanager
from hashlib import sha256
import json
import shutil
import signal
import sys

from xumi_tools.coverage import require
from xumi_tools.process import execute, replay
from xumi_tools.project import ProjectError, build, digest, encoded
from . import ARGS, fingerprint, lines


@contextmanager
def edit(path, data):
    previous = path.read_bytes() if path.is_file() else None
    try:
        path.write_bytes(data)
        yield
    finally:
        if previous is None:
            path.unlink()
        else:
            path.write_bytes(previous)


def project(t, cache, create):
    manifest = t.app / "xdl.toml"
    lock = t.app / "xdl.lock"
    if create:
        build(manifest, t.exe, write_lock=True)
    frozen = digest(lock)
    first = build(manifest, t.exe, cache=cache, locked=True)
    require(first.report["compiler_sha256"] == digest(t.exe), "different project compiler")
    (t.out / "project.json").write_bytes(encoded(first.report))
    faults = {}
    conflict = t.app / "stdlib/user/lookup.xdl"
    conflict.parent.mkdir()
    for source, data, code in (
        ("code.hex", b"0a\na4\nff\n", "E_LOCK"),
        ("lib/user/Lookup.xdl", (t.app / "lib/user/Lookup.xdl").read_bytes() + b"\n", "E_LOCK"),
        ("stdlib/trial/XStored.xdl", (t.app / "stdlib/trial/XStored.xdl").read_bytes() + b"\n", "E_LOCK"),
        ("stdlib/user/lookup.xdl", (t.app / "lib/user/lookup.xdl").read_bytes(), "E_LIBRARY"),
    ):
        with edit(t.app / source, data):
            try:
                build(manifest, t.exe, cache=cache, locked=True)
            except ProjectError as error:
                require(error.code == code, (source, error))
                faults[source] = dict(code=error.code, error=str(error))
            else:
                raise ValueError(f"accepted stale project: {source}")
            require(digest(lock) == frozen, "changed project lock")
    conflict.parent.rmdir()
    (t.out / "refusals.json").write_bytes(encoded(faults))
    restored = build(manifest, t.exe, cache=cache, locked=True)
    clean = build(manifest, t.exe, locked=True)
    require(first.artifacts == restored.artifacts == clean.artifacts
            and restored.report["units"]["@root"]["state"] == "reused", "cache did not recover")
    return first.artifacts, first.report["units"]["@root"]["state"], {k: v["code"] for k, v in faults.items()}


def token(text, pin):
    row = text.splitlines()[pin["line"] - 1]
    return row[pin["column"] - 1:pin["end_column"] - 1]


def positions(instances, logical, physical, expected):
    """Keep V1 logical coordinates unchanged. Check the new view on its own emitted RTL."""
    views = {}
    for path, site in instances.items():
        refs = site["connections"]
        extra = site.pop("bound_connections", None)
        if expected is None:
            expected = extra is not None
        require((extra is not None) == expected, f"wrong binding view: {path}")
        if extra is not None:
            require(extra.keys() == refs.keys(), "missing physical connection")
            views[path] = extra
        for port, ref in refs.items():
            for lang in ("sv", "v"):
                pin = ref[lang]
                require(token(logical[lang], pin) == pin["name"] == port, f"wrong logical pin: {port}")
                if extra is not None:
                    bound = extra[port][lang]
                    require(token(physical[lang], bound) == bound["name"] == port
                            and bound["line"] != pin["line"], f"wrong bound pin: {port}")
    count = sum(len(pins) for pins in views.values()) * 2
    require(count == (24 if expected else 0), "wrong physical pin count")
    return dict(positions=count, sha256=fingerprint(views) if views else None)


def extension(t, create, expected):
    ext = ("--extension", "bank/local")
    lock = t.app / "bank.lock"
    if create:
        t.run("lock", *ext, "--emit", "extension-lock", "-o", lock)
    require(t.run("relock", *ext, "--emit", "extension-lock") == lock.read_text(), "changed extension lock")
    args = ("bank/Bank.xdl", *ext, "--extension-lock", "bank.lock")
    command = (*args, "--sim", "bank/short.jsonl")
    trace = t.run("bank", *command)
    require(json.loads(trace.splitlines()[-1])["checked"] == 4, "short extension trace")
    request = dict(version=1, top=args[0], extensions=["bank/local"], extension_lock="bank.lock",
                   sim="bank/short.jsonl")
    reply = json.loads(t.run("bank-v1", "--session-v1", stdin=lines([request])))
    require(reply["ok"] and reply["trace"] == [json.loads(s) for s in trace.splitlines()], "extension V1")
    binding = json.loads(t.run("binding", *args, "--device", "lab", "--emit", "binding"))
    require(binding["physical_verification"] == "not_run" and binding["device"] == "lab"
            and {k: v["binding"] for k, v in binding["instances"].items()}
            == {"Bank.choose": "local.cells.gate", "Bank.left.stage": "local.cells.reg",
                "Bank.right.stage": "local.cells.reg"}, "extension bindings")
    logical, physical = {}, {}
    for fmt in ("sv", "v"):
        logical[fmt] = t.run(f"logical-{fmt}", *args, "--emit", fmt)
        physical[fmt] = rtl = t.run(f"bank-{fmt}", *args, "--device", "lab", "--emit", fmt)
        require(sha256(rtl.encode()).hexdigest() == binding["sha256"]["bound." + fmt], "different bound RTL")
    view = positions(binding["instances"], logical, physical, expected)
    model = t.app / "bank/local/LabReg.v"
    frozen = digest(lock)
    with edit(model, model.read_bytes() + b"\n"):
        t.run("stale-bank", *command, code=1, error="E_LOCK:")
        refusal = json.loads(t.run("stale-bank-v1", "--session-v1", stdin=lines([request]), code=1))
        require(refusal["diagnostic"]["code"] == "E_LOCK" and digest(lock) == frozen, "stale extension")
    require(t.run("bank-again", *command) == trace, "extension recovery")
    # The binding report records absolute physical sources. Verify every spelling and
    # content before rebasing just those exact strings, including source-table keys.
    sources = {str(path): digest(path) for path in (t.app / "bank/local").glob("*.xdl")}
    require(binding["sources"] == (sources | {args[0]: digest(t.app / args[0])}), "wrong bank sources")
    normalized = json.dumps(binding, sort_keys=True)
    for path in sources:
        normalized = normalized.replace(json.dumps(path), json.dumps(path.removeprefix(str(t.app) + "/")))
    common = dict(lock=frozen, binding=fingerprint(json.loads(normalized)), trace=fingerprint(trace),
                  logical=fingerprint(logical), stale="E_LOCK")
    return common, view


def readonly(t):
    # Keep a non-empty artifact at the exact output path. Testing only a missing
    # directory cannot distinguish a clean refusal from truncation before failure.
    output = t.out / "existing.json"
    original = b'{"previous": true}\n'
    output.write_bytes(original)
    output.chmod(0o400)
    args = (*ARGS, "--emit", "signature", "-o", output)
    try:
        t.run("readonly", *args, code=1, error="Permission denied")
        require(output.read_bytes() == original, "clobbered read-only output")
    finally:
        output.chmod(0o600)
    t.run("writable", *args)
    require(digest(output) == digest(t.logs / "signature/stdout"), "wrong output after permission repair")
    return dict(error=13, retained=True, restored=digest(output))


def processes(t):
    """Inject controlled faults in separate trusted child processes. No real crash is inferred."""
    base = t.out / "process"
    base.mkdir()
    source = "XStored.xdl"
    shutil.copyfile(t.app / "stdlib/trial" / source, base / source)
    denied = base / "no-permission"
    denied.write_text("#!/bin/sh\nexit 0\n")
    denied.chmod(0o600)
    py = (sys.executable, "-I", "-c")
    faults = (
        ("missing", (base / "no-such-tool",), "launch_error"),
        ("permission", (denied,), "launch_error"),
        ("timeout", (*py, "import time; time.sleep(30)"), "timeout"),
        ("signal", (*py, "import resource, os, signal; resource.setrlimit(resource.RLIMIT_CORE,(0,0)); "
                         "os.kill(os.getpid(),signal.SIGSEGV)"), "signal"),
        ("exit", (*py, "raise SystemExit(139)"), "exit_error"),
        ("empty", (*py, "open('report.json','w').close()"), "missing_output"),
        ("diagnostic", (*py, "print('ERROR: simulated tool error')"), "diagnostic"),
    )
    summary = {}
    args = (source, "--emit", "signature", "-o", "report.json")
    for name, tool, status in faults:
        params = dict(records=base / name, inputs=(source,), outputs=("report.json",))
        cmd = execute(base, *tool, *args, timeout=0.1 if name == "timeout" else 10, **params)
        repeated = replay(cmd.directory)
        fixed = execute(base, t.exe, *args, **params)
        for trial in (cmd, repeated, fixed):
            require(digest(trial.directory / "inputs" / source) == digest(base / source), "changed retry input")
        require(cmd.status == repeated.status == status and fixed.status == "ok", (name, cmd.report))
        if name in ("permission", "missing"):
            errno = 13 if name == "permission" else 2
            require(f"Errno {errno}" in cmd.report["launch_error"], cmd.report)
        if name == "signal":
            require(cmd.report["signal"] == signal.SIGSEGV, "wrong signal")
        if name == "exit":
            require(cmd.report["returncode"] == 139 and cmd.report["signal"] is None, "false signal")
        report = fixed.directory / "work/report.json"
        signature = json.loads(report.read_bytes())
        require(signature["module"] == "XStored" and signature["parameters"] == {"W": 8}, "bad recovery")
        summary[name] = dict(status=status, replay=repeated.status, recovered=fixed.status, report=digest(report))
    return summary
