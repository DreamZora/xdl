"""Preserve the first draft before disclosing a compiler diagnostic."""
from difflib import SequenceMatcher
import json
import re
from shutil import copyfile

from ..stage39c import require
from ..stage45ai.grade import execute
from ..stage48ai.grade import digest, reject, simulate
from . import FILES, material
from .oracle import corrupt, design, expected, vectors


def receive(task, packet, path):
    name = FILES[task[0]]
    extras = {file.name for file in packet.iterdir()} - {name, "TASK.txt", "start", "end"}
    if (packet/"TASK.txt").read_bytes() != material(task)["TASK.txt"].encode():
        extras.add("TASK.txt")
    path.mkdir(parents=True)
    for file in ("start", "end", name):
        copyfile(packet/file, path/file)
    (path/"extra.json").write_text(json.dumps(sorted(extras))+"\n")


def method(task, text):
    head, _, tail = material(task)[FILES[task[0]]].split("\n\n")
    if task == "b-native":
        header = re.escape(head).replace("return\\ x", r"return\s+[^{}]+")
        match = re.match(header+r"\n", text)
        if not match or match.group() == head+"\n":
            return False
        head = match.group()[:-1]
    if not (text.startswith(head+"\n") and text.endswith("\n"+tail)):
        return False
    section = re.sub(r"//[^\n]*", "", text[len(head):-len(tail)])
    if re.search(r"\b(reg|next|drive|ram|port|write|inst)\b", section):
        return False
    if task.endswith("plain"):
        return not re.search(r"\b(for|fn|struct|enum|interface|pack)\b", section)
    if task[0] == "a":
        return (all(re.search(rf"\b{word}\b", section) for word in ("for", "if", "else"))
                and all(re.search(rf"src\s*\.\s*{pin}\b", section)
                        for pin in ("data", "heads", "seed")))
    return all(re.search(rf"\b{word}\b", section) for word in ("Phase", "Prefix", "score", "Mark", "pack"))


def submission(task, path, seconds):
    name = FILES[task[0]]
    inputs = material(task)
    text = (path/name).read_bytes().decode()
    diff = SequenceMatcher(None, inputs[name].splitlines(), text.splitlines()).get_opcodes()
    elapsed = int((path/"end").read_text()) - int((path/"start").read_text())
    return dict(extra=json.loads((path/"extra.json").read_bytes()), elapsed_ns=elapsed,
                within_budget=0 <= elapsed <= seconds*10**9, method=method(task, text),
                added=sum(d-c for tag, _, _, c, d in diff if tag != "equal"),
                removed=sum(b-a for tag, a, b, _, _ in diff if tag != "equal"),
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
    top = graph
    signals = top["signals"]
    for side, ports in (("input", d.inputs), ("output", d.outputs)):
        actual = {k: v["width"] for k, v in signals.items()
                  if v["direction"] == side and k != "clk"}
        require(actual == ports, f"wrong {side} ports")
    registers = {k: v["width"] for k, v in signals.items() if v["role"] == "register"}
    expected = dict(full=1, held=4*width) if task[0] == "a" else dict(phase=2, saved=width+1)
    require(registers == expected, "changed state")
    return dict(top_nodes=len(top["nodes"]), state=sum(registers.values()))


def template(task, path, compiler, width):
    rows, _ = vectors(task[0], width)
    args = command(task, compiler, width)
    old = expected(task[0], width, [r["inputs"] for r in rows], old=True)
    normal = simulate(path, args, old)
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
        report["faults"] = {}
        for label, bad, (first, phase) in corrupt(task[0], width, rows):
            result = reject(simulate(path, args, bad))
            require(f"sample {first} phase={phase} " in result["error"], "wrong first difference")
            report["faults"][label] = dict(**result, sample=first, phase=phase)
        report["passed"] = True
    return report
