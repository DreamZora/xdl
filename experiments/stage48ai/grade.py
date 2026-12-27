"""Submission gate and replay. Failures remain part of the paired record."""
from difflib import SequenceMatcher
from hashlib import sha256
import json
import re

from ..stage39c import require
from ..stage45ai.grade import execute
from . import FILES, material
from .oracle import corrupt, design, original, vectors


def digest(text):
    return sha256(text.encode()).hexdigest()


def receive(task, packet, path):
    name = FILES[task[0]]
    extras = {file.name for file in packet.iterdir()} - {name, "TASK.txt", "start", "end"}
    if (packet/"TASK.txt").read_text() != material(task)["TASK.txt"]:
        extras.add("TASK.txt")
    path.mkdir(parents=True)
    for file in ("start", "end", name):
        (path/file).write_bytes((packet/file).read_bytes())
    (path/"extra.json").write_text(json.dumps(sorted(extras))+"\n")


def method(task, text):
    template = material(task)[FILES[task[0]]]
    head, _, tail = template.split("\n\n")
    if not (text.startswith(head+"\n") and text.endswith("\n"+tail)):
        return False
    section = re.sub(r"//[^\n]*", "", text[len(head):-len(tail)])
    if re.search(r"\b(reg|inst|next|drive|ram|port|write)\b", section):
        return False
    operations = re.findall(r"\b(shl|shr|sar|repeat)\s*\(", section)
    if task.endswith("explicit"):
        return not operations
    if task[0] == "a":
        return "shl" in operations and "shr" in operations
    return "sar" in operations and operations.count("repeat") >= 2


def submission(task, path, budget):
    name = FILES[task[0]]
    inputs = material(task)
    text = (path/name).read_text()
    edits = SequenceMatcher(None, inputs[name].splitlines(), text.splitlines()).get_opcodes()
    elapsed = int((path/"end").read_text()) - int((path/"start").read_text())
    return dict(extra=json.loads((path/"extra.json").read_bytes()), elapsed_ns=elapsed,
                within_budget=0 <= elapsed <= budget*10**9, method=method(task, text),
                added=sum(d-c for tag, _, _, c, d in edits if tag != "equal"),
                removed=sum(b-a for tag, a, b, _, _ in edits if tag != "equal"),
                packet={k: digest(v) for k, v in inputs.items()}, answer=digest(text), size=len(text.encode()))


def command(task, compiler, width=None):
    result = [compiler, FILES[task[0]]]
    if width is not None:
        result.extend(["-P", f"W={width}"])
    return result


def public(task, path, compiler):
    code, _, error = execute(path, command(task, compiler)+["--emit", "ir"])
    return dict(exit=code, diagnostic=error.strip()[:800])


def structure(task, width, graph):
    d = design(task[0], width)
    signals = graph["signals"]
    for side, ports in (("input", d.inputs), ("output", d.outputs)):
        actual = {k: v["width"] for k, v in signals.items()
                  if v["direction"] == side and k != "clk"}
        require(actual == ports, f"wrong {side} ports")
    registers = {k: v["width"] for k, v in signals.items() if v["role"] == "register"}
    expected = (dict(value_q=width) if task[0] == "a" else
                dict(valid_q=1, reading_q=width, distance_q=5, half_q=1, invert_q=1,
                     label_q=3, done_q=1, packet_q=width+9))
    require(registers == expected, "changed state")
    return dict(nodes=len(graph["nodes"]), state=sum(registers.values()))


def simulate(path, args, rows):
    stimulus = "".join(json.dumps(r, sort_keys=True)+"\n" for r in rows)
    (path/"rows.jsonl").write_text(stimulus)
    code, text, error = execute(path, args+["--sim", "rows.jsonl", "--batch-size", "64"])
    if code:
        return dict(vectors=digest(stimulus), error=error.strip()[:600])
    lines = text.splitlines()
    end = dict(samples=len(rows), checked=len(rows), engine="interpreter", status="ok")
    require(len(lines) == len(rows)+1 and json.loads(lines[-1]) == end, "incomplete trace")
    return dict(vectors=digest(stimulus), trace=digest(text))


def reject(result):
    require("E_MISMATCH" in result.get("error", ""), result)
    return result


def template(task, path, compiler, width):
    rows, _ = vectors(task[0], width)
    args = command(task, compiler, width)
    normal = simulate(path, args, original(task[0], rows, width))
    require("trace" in normal, normal)
    return dict(original=normal, unmodified=reject(simulate(path, args, rows)))


def grade(task, path, compiler, width):
    rows, counts = vectors(task[0], width)
    args = command(task, compiler, width)
    report = dict(coverage=counts, cycles=len(rows), passed=False)
    code, text, error = execute(path, args+["--emit", "ir"])
    if code:
        return report | dict(error=error.strip()[:600])
    try:
        report.update(structure(task, width, json.loads(text)))
    except (KeyError, ValueError) as e:
        report["structure_error"] = str(e)
    report.update(simulate(path, args, rows))
    if "trace" in report and "structure_error" not in report:
        report["faults"] = {label: reject(simulate(path, args, bad))
                            for label, bad in corrupt(task[0], rows)}
        report["passed"] = True
    return report
