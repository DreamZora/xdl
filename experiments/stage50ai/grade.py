"""Preserve the first draft before disclosing a compiler diagnostic."""
from difflib import SequenceMatcher
import json
import re
from shutil import copyfile

from ..stage39c import require
from ..stage45ai.grade import execute
from ..stage48ai.grade import digest, reject, simulate
from . import FILES, LIB, material
from .oracle import corrupt, design, rows_for, vectors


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
    if not (text.startswith(head+"\n") and text.endswith("\n"+tail)):
        return False
    section = re.sub(r"//[^\n]*", "", text[len(head):-len(tail)])
    if re.search(r"\b(reg|next|drive|ram|port|write)\b", section):
        return False
    native = re.findall(r"\b(umul|smul)\s*\(", section)
    calls = re.findall(r"\bP\s*\.\s*(XUnsignedProduct|XSignedProduct)\b", section)
    unsigned = task[0] == "a"
    if task.endswith("library"):
        return not native and set(calls) == {"XUnsignedProduct" if unsigned else "XSignedProduct"}
    return not re.search(r"\binst\b", section) and set(native) == {"umul" if unsigned else "smul"}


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
    if task.endswith("library"):
        result.extend(["--library", f"std.product={LIB}"])
    if width is not None:
        result.extend(["-P", f"W={width[0]}", "-P", f"S={width[1]}"])
    return result


def public(task, path, compiler):
    code, _, error = execute(path, command(task, compiler)+["--emit", "ir"])
    return dict(exit=code, diagnostic=error.strip()[:800])


def structure(task, width, graph):
    w, s = width
    d = design(task[0], width)
    if task.endswith("library"):
        definitions = graph["definitions"]
        require(not any(x["role"] == "register" for k, leaf in definitions.items() if k != d.top
                        for x in leaf["signals"].values()), "unexpected library state")
        top = definitions[d.top]
    else:
        top = graph
    signals = top["signals"]
    for side, ports in (("input", d.inputs), ("output", d.outputs)):
        actual = {k: v["width"] for k, v in signals.items()
                  if v["direction"] == side and k != "clk"}
        require(actual == ports, f"wrong {side} ports")
    registers = {k: v["width"] for k, v in signals.items() if v["role"] == "register"}
    expected = (dict(offset_q=w+s+1) if task[0] == "a" else
                dict(valid_q=1, reading_q=w, baseline_q=w, reverse_q=1, gain_q=s,
                     tag_q=2, done_q=1, response=w+s+1, echo=2))
    require(registers == expected, "changed state")
    return dict(top_nodes=len(top["nodes"]), state=sum(registers.values()))


def template(task, path, compiler, width):
    rows, _ = vectors(task[0], width)
    args = command(task, compiler, width)
    old = rows_for(task[0], width, [r["inputs"] for r in rows], original=True)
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
        for label, bad, first in corrupt(task[0], width, rows):
            result = reject(simulate(path, args, bad))
            require(f"sample {first} phase=after " in result["error"], "wrong first difference")
            report["faults"][label] = dict(**result, sample=first)
        report["passed"] = True
    return report
