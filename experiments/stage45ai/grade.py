"""Freeze participant files, check default elaboration first and grade later."""

from difflib import SequenceMatcher
import json
from pathlib import Path
import re
import subprocess

from ..stage39c import require
from . import digest, material
from .hidden import design, vectors


def files(task):
    return [k for k in material(task) if k.endswith(".xdl")]


def checkin(task, packet, out):
    out.mkdir(parents=True)
    names = files(task)
    extra = set(x.name for x in packet.iterdir()) - set(names) - {"TASK.txt", "start", "end"}
    if (packet/"TASK.txt").read_text() != material(task)["TASK.txt"]:
        extra.add("TASK.txt")
    for x in (*names, "start", "end"):
        (out/x).write_bytes((packet/x).read_bytes())
    (out/"extra.json").write_text(json.dumps(sorted(extra))+"\n")


def submission(task, path, budget=300):
    start, end = [int((path/file).read_text()) for file in ("start", "end")]
    changed = {}
    for name in files(task):
        before, after = material(task)[name], (path/name).read_text()
        edits = SequenceMatcher(None, before.splitlines(), after.splitlines()).get_opcodes()
        changed[name] = dict(sha256=digest(after), bytes=len(after.encode()),
                             added=sum(d-c for tag, _, _, c, d in edits if tag != "equal"),
                             removed=sum(b-a for tag, a, b, _, _ in edits if tag != "equal"))
    extra = json.loads((path/"extra.json").read_bytes())
    return dict(elapsed_ns=end-start, files=changed, extra=extra,
                within_budget=0 <= end-start <= budget*10**9)


def command(task, compiler, p=None):
    top, *lib = files(task)
    args = [compiler, top]
    if lib:
        args.extend(["--lib", lib[0]])
    if p is not None:
        args.extend(["-P", ("HOLD=" if lib else "BASE=")+str(p)])
    return args


def execute(work, cmd):
    result = subprocess.run(cmd, cwd=work, capture_output=True, text=True, timeout=15)
    return result.returncode, result.stdout, result.stderr


def public(task, work, compiler):
    code, _, details = execute(work, command(task, compiler)+["--emit", "ir"])
    return dict(exit=code, diagnostic=details.strip()[:800])


def check_graph(task, p, ir):
    kind = task[0]
    d = design(kind, p)
    definitions = ir["definitions"] if kind == "a" else {ir["module"]: ir}
    top = definitions[d.top]
    if kind == "a":
        leaves = [(definitions[top["instances"][name]["definition"]], p+i)
                  for i, name in enumerate(("left", "right"))]
        require(len(definitions) == 3 and not any(x["role"] == "register"
                for x in top["signals"].values()), "unexpected implementation")
    else:
        leaves = [(top, p)]
    widths = lambda side: {k: x["width"] for k, x in top["signals"].items()
                           if x["direction"] == side and k != "clk"}
    require(widths("input") == d.inputs and widths("output") == d.outputs, "port widths")
    for leaf, base in leaves:
        signals = leaf["signals"]
        w = (base+1).bit_length()
        regs = {name: signal["width"] for name, signal in signals.items()
                if signal["role"] == "register"}
        if kind == "a":
            expected = dict(run_q=w, level_q=1, pulse_q=1)
            require(leaf["parameters"] == {"HOLD": base}, "wrong specialization")
            key = "limit"
        else:
            expected = dict(amount_q=w, price_q=w+1, ticket_q=5, tag_q=5, priority_q=1,
                            valid_q=1, done_q=1, special_q=1, rush_q=1)
            key = "fee"
        require(regs == expected and signals[key]["width"] == w, "registers or fee width")
    return sum(len(x["nodes"]) for x in definitions.values())


def grade(task, p, work, compiler):
    rows, counts = vectors(task[0], p)
    text = "".join(json.dumps(r, sort_keys=True)+"\n" for r in rows)
    (work/"check.jsonl").write_text(text)
    report = dict(vectors=digest(text), cycles=len(rows), coverage=counts, passed=False)
    args = command(task, compiler, p)
    code, body, err = execute(work, args+["--emit", "ir"])
    if code:
        return report | dict(error=err[:500])
    try:
        report["nodes"] = check_graph(task, p, json.loads(body))
    except (ValueError, KeyError) as e:
        report["structure_error"] = str(e)
    code, body, err = execute(work, args+["--sim", "check.jsonl", "--batch-size", "64"])
    if code:
        return report | dict(error=err[:500])
    lines = body.splitlines()
    end = dict(samples=len(rows), checked=len(rows), engine="interpreter", status="ok")
    require(len(lines) == len(rows)+1 and json.loads(lines[-1]) == end, "incomplete simulation")
    report.update(passed="structure_error" not in report, trace=digest(body))
    return report


def style(task, directory):
    text = (directory/files(task)[-1]).read_text()
    text = re.sub(r"//[^\n]*", "", text)
    wire = "fee" if task[0] == "b" else "limit"
    found = re.findall(rf"\blet\s+{wire}\s*([:=])", text)
    if task.endswith("typed"):
        return found == [":"] and not re.search(r"\blet\s+zero\b", text)
    return found == ["="] and bool(re.search(r"\blet\s+zero\s*=", text))
