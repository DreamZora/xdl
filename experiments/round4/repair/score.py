"""Replay sealed source snapshots independently of their public command logs."""
import argparse
from difflib import SequenceMatcher
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from ...evidence_output import save_report
from . import HERE, ORDER, command, material, vectors
from .freeze import content, freeze

PHASES = ("first", "final")
TEMPLATE = {"mask": {"Mask.xum", "Store.xum"}, "bus": {"Join.xum", "Slot.xum"},
            "sign": {"Dot.xum", "Tile.xum"}, "last": {"Cursor.xum", "Readout.xum"}}


def delta(base, proposal):
    changes = {}
    for name, old in base.items():
        if old == proposal[name]:
            continue
        a, b = old.splitlines(), proposal[name].splitlines()
        keep = sum(m.size for m in SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks())
        changes[name] = dict(added=len(b)-keep, deleted=len(a)-keep)
    return changes


def shape(ir):
    def ports(group):
        return {k: {a: b for a, b in v.items() if a != "at"} for k, v in group.items()}

    shape = {}
    for name, d in ir["definitions"].items():
        sig = d["signature"]
        calls = {inst: (child["definition"], child["controls"], child["domain"])
                 for inst, child in d.get("instances", {}).items()}
        shape[name] = (d["parameters"], ports(sig["inputs"]), ports(sig["outputs"]),
                       ports(sig["domains"]), sig["latch"], calls)
    return ir["top"], shape


def score(task, draft, compiler, *, sealed=False):
    base = material(task, sealed=sealed)
    changed = delta(base, draft)
    editable = {Path(p).with_suffix(".xdl").name for p in TEMPLATE[task]} if sealed else TEMPLATE[task]
    record = dict(files=changed, outside=sorted(changed.keys()-editable))
    hidden = content(task, True)
    with TemporaryDirectory(prefix="xumi-repair-") as tmp:
        root = Path(tmp)
        inputs = root/"hidden.jsonl"
        inputs.write_text(hidden)
        cmd = [compiler, *command(task, sealed=sealed)]

        def compile_ir(files):
            for path, value in files.items():
                (root/path).write_text(value)
            return subprocess.run([*cmd, "--emit", "ir"], cwd=root,
                                  timeout=15, capture_output=True, text=True)

        original = compile_ir(base)
        if original.returncode:
            raise RuntimeError(f"reference failed to compile {original.stderr[:260]}")
        start = perf_counter_ns()
        build = compile_ir(draft)
        if build.returncode:
            return record | dict(result="compile", error=build.stderr.strip()[:600]), perf_counter_ns()-start
        if shape(json.loads(original.stdout)) != shape(json.loads(build.stdout)):
            return record | dict(result="interface"), perf_counter_ns()-start
        p = subprocess.run([*cmd, "--sim", inputs.name], cwd=root,
                           timeout=15, capture_output=True, text=True)
        elapsed = perf_counter_ns()-start
    rows = p.stdout.splitlines()
    if p.returncode:
        kind = "mismatch" if p.returncode == 1 and "E_MISMATCH" in p.stderr else "tool_error"
        return record | dict(result=kind, error=p.stderr.strip()[:600], checked=len(rows)), elapsed
    total = hidden.count("\n")
    if p.stderr or len(rows) != total+1 or json.loads(rows[-1]) != dict(
            checked=total, samples=total, engine="interpreter", status="ok"):
        return record | dict(result="tool_error", error="invalid completion"), elapsed
    for i, (row, expected) in enumerate(zip(rows[:-1], vectors(task, True), strict=True), 1):
        check = dict(sample=i, before=expected.get("before"), after=expected["expect"])
        if row != json.dumps(check, sort_keys=True, separators=(",", ":")):
            return record | dict(result="mismatch", error=f"sample {i}: different observation"), elapsed
    return record | dict(result="pass", checked=total, trace_sha256=sha256(p.stdout.encode()).hexdigest()), elapsed


def grade(name, folder, compiler):
    task = name.split("-")[0]
    sealed = folder.resolve() == (HERE/"answers"/name).resolve()
    base = material(task, sealed=sealed)
    session = json.loads((folder/"session.json").read_text())
    if session["extra_files"] or session["changed_tools"]:
        raise ValueError(f"unexpected files in {name}")
    grades = {}
    for phase in PHASES:
        sub = session["submitted"].get(phase)
        if sub is None:
            grades[phase] = dict(result="missing")
            continue
        if sub["sha256"].keys() != base.keys():
            raise ValueError("unexpected submission inventory")
        answer = base.copy()
        for filename, digest in sub["sha256"].items():
            path = folder/phase/filename
            if path.exists():
                answer[filename] = path.read_text()
            if sha256(answer[filename].encode()).hexdigest() != digest:
                raise ValueError(f"sealed answer changed at {name}/{phase}/{filename}")
        if sub["elapsed_ns"] > 300*10**9:
            grades[phase] = dict(result="timeout")
            continue
        try:
            report, elapsed = score(task, answer, compiler, sealed=sealed)
        except subprocess.TimeoutExpired:
            report, elapsed = dict(result="tool_timeout"), None
        grades[phase] = report | dict(score_wait_ns=elapsed)
    return grades


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    cli.add_argument("--answers", type=Path, default=HERE/"answers")
    cli.add_argument("--json", type=Path)
    cli.add_argument("--verify", action="store_true", help="compare with sealed grades except timing and compiler ID")
    args = cli.parse_args()
    if freeze() != json.loads((HERE/"frozen.json").read_text()):
        raise ValueError("precommitted workloads changed")
    compiler = args.compiler.resolve(strict=True)
    report = dict(compiler_sha256=sha256(compiler.read_bytes()).hexdigest(), scores={})
    for name in ORDER:
        grades = grade(name, args.answers/name, compiler)
        report["scores"][name] = grades
        print(name, *(grades[p]["result"] for p in PHASES), flush=True)
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        try:
            save_report(args.json, json.dumps(report, ensure_ascii=False, indent=2)+"\n")
        except FileExistsError:
            cli.error(f"{args.json}: refusing to overwrite scores; choose a new file")
    if args.verify:
        frozen = json.loads((HERE/"results.json").read_text())
        for item in (report, frozen):
            for rounds in item["scores"].values():
                for grade_info in rounds.values():
                    grade_info.pop("score_wait_ns", None)
        if frozen["scores"] != report["scores"]:
            raise SystemExit("different scores or traces")
        print("matched sealed results, compiler", report["compiler_sha256"])


if __name__ == "__main__":
    main()
