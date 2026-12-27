"""Replay the frozen naming collisions. The Rust compiler always sees ordinary XDL."""
from dataclasses import asdict
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from . import explain, parse, propose
from ...stage7a.runner import invoke, success
from ...stage7d.measure import digest
from ...syntax.parser import tokenize
from ...syntax.verify_rtl import ROOT

EXAMPLES = ROOT / "examples"
INPUTS = {
    "dsp/Cordic": "a7670a109995864a4426b64a93697adf83becc1c1e43aec6afab6fe47610e12b",
    "dsp/CordicShift": "1e9b9917ab1f8cffb3a0082bcf5e81d67531da7b8bc495c1125db6170c469bda",
    "rle/Rle": "0aab6672c81f9e84ff40691b67d993418f20ab0c4a86d661f715e1526d994e70",
    "conv/Quant": "c6c9748b28bc44fed687a62f06f60bf39ffa5f96ea029bff020076c2677ce6bf",
    "window/Window": "0bdecbb7e3a1fba7d95791ff3f87dcb6bf95d0f877336fd2fb20c054b987819f",
    "storage/event": "0bd759ff1b3818201062693ccb301b9fca84bfd36b61aa6973c58e60bdae2216",
    "storage/async_fifo": "282290236925da6df0ebdcdeaafdb0d2fc2d4c6ad594f6911819f576fee6efa6",
}
CASES = {
    "dsp/Cordic": ("launch", "accept", 17, 13, 5),
    "rle/Rle": ("pop", "send", 19, 13, 5),
    "conv/Quant": ("lane", "channel", 3, 37, 5),
    "window/Window": ("take", "from", 24, 13, 9),
}
TARGETS = ("sv", "v", "rtlil", "gates")


def load(key):
    path = EXAMPLES / (key + ".xdl")
    if digest(path) != INPUTS[key]:
        raise ValueError(f"{path} changed since be5cfb157fbe")
    return path.read_bytes().decode()


def conflict(text, name, word):
    # Seed only identifier tokens in the known single-binding fixtures.
    lines = text.split("\n")
    for t in reversed(tokenize(text)):
        if t.text == name:
            line, start = lines[t.line-1], t.column-1
            lines[t.line-1] = line[:start] + word + line[start+len(name):]
    return "\n".join(lines)


def reject(work, args, text, diagnostic):
    (work / args[1]).write_text(text)
    p = invoke(work, args, "--emit", "ir")
    if p.returncode != 1 or p.stdout or p.stderr.strip() != f"{args[1]}:{diagnostic}":
        raise ValueError(f"expected {diagnostic}, got {p.stderr[:250]}")
    return p.stderr.strip()


def normalized(obj, name, module):
    """Erase only declared spelling, its qualified identity and span columns."""
    if isinstance(obj, list):
        return [normalized(x, name, module) for x in obj]
    if isinstance(obj, dict):
        return {normalized(k, name, module): normalized(v, name, module)
                for k, v in obj.items() if k not in ("column", "end_column")}
    if isinstance(obj, str):
        return {name: "$binding", f"{module}.{name}": "$qualified"}.get(obj, obj)
    return obj


def check_outputs(work, args, name, module):
    mapping = success(invoke(work, args, "--emit", "netmap"))
    meta = json.loads(mapping)["definitions"][module]["signals"][name]
    (work / "out.json").write_text(mapping)
    verify = ["--verify-map", "out.json"]
    outputs = {}
    for target in TARGETS:
        code = success(invoke(work, args, "--emit", target))
        row = meta[target]
        line = code.splitlines()[row["line"]-1]
        if target in ("v", "sv"):
            spelling = "\\alias " if name == "alias" else name
            if line[row["column"]-1:row["end_column"]-1] != spelling or row["name"] != spelling:
                raise ValueError(f"{target}: wrong declaration {line}")
        elif row["name"] != name or "\\" + name not in line.split():
            raise ValueError(f"{target}: wrong signal {line}")
        path = work / ("out." + target)
        path.write_text(code)
        verify.extend(("--verify-" + target, path.name))
        outputs[target] = digest(path)
    success(invoke(work, args, *verify))
    return outputs


def sample(work, binary, key, quick):
    name, word, line, col, count = CASES[key]
    text = load(key)
    bad = conflict(text, name, word)
    args = [binary, Path(key).name + ".xdl"]
    libs = ()
    if key == "dsp/Cordic":
        libs = (load("dsp/CordicShift"),)
        (work / "CordicShift.xdl").write_text(libs[0])
        args.extend(("--lib", "CordicShift.xdl"))
    diagnostic = reject(work, args, bad,
                        f"{line}:{col}: E_NAME: expected an identifier, got {word} "
                        f"(end column {col + len(word)})")
    try:
        parse(bad, "context", libs)
    except ValueError as exc:
        if word != "from" or not str(exc).startswith(f"{line}:{col}: E_NAME:"):
            raise
        context = "E_NAME"
    else:
        if word == "from":
            raise ValueError("unexpected expansion of contextual names")
        context = "parsed"
    parse(bad, "reduced", libs)
    # Only the owner of the isolated Quant fixture opts in to renaming an input.
    isolated = key == "conv/Quant"
    suggestion = explain(bad, diagnostic, libs=libs, isolated=isolated)
    repair = propose(bad, word, libs=libs, preferred=name, isolated=isolated)
    if (len(repair.spans) != count or repair.spans[0] != (line, col, col + len(word))
            or text != repair.repaired):
        raise ValueError(f"{key}: wrong source or binding after round trip")
    results = {}
    variants = {name: text, suggestion.suggested: suggestion.repaired}
    if key == "rle/Rle":
        variants["alias"] = propose(bad, word, preferred="alias").repaired
    for spelling, source in variants.items():
        (work / args[1]).write_text(source)
        raw = json.loads(success(invoke(work, args, "--emit", "ir")))
        graph = normalized(raw, spelling, repair.module)
        if spelling == name:
            original = graph
        elif graph != original:
            raise ValueError(f"{key}: changed IR for {spelling}")
        if not quick:
            results[spelling] = check_outputs(work, args, spelling, repair.module)
    return dict(diagnostic=diagnostic, kind=repair.kind, spans=repair.spans,
                suggestion=suggestion.suggested, context=context, reduced="parsed",
                edits=count, changed_lines=len({row for row, _, _ in repair.spans}),
                input_bytes=len(bad.encode()), restored_bytes=len(text.encode()),
                ir_sha256=sha256(json.dumps(original, sort_keys=True).encode()).hexdigest(),
                outputs=results)


def mixed(work, binary, name, text):
    """Compile actual repaired endpoints, including a reserved operation word."""
    args = [binary, name]
    source = text.replace("send link(valid_in", "let send = valid_in\n        send link(send")
    diagnostic = reject(work, args, source,
                        "11:13: E_NAME: expected an identifier, got send (end column 17)")
    proposal = explain(source, diagnostic)
    expected = text.replace("send link(valid_in", "let send_data = valid_in\n        send link(send_data")
    if proposal.repaired != expected:
        raise ValueError("repair changed the send statement")
    (work / name).write_text(proposal.repaired)
    rust = json.loads(success(invoke(work, args, "--emit", "ir")))
    refs = [n["at"] for n in rust["nodes"] if n.get("signal") == "send_data"]
    if refs != [dict(line=12, column=19, end_column=28)]:
        raise ValueError("missing repaired send operand")
    ambiguous = reject(work, args, text.replace("link", "send"),
                       "8:13: E_NAME: expected an identifier, got send (end column 17)")
    return dict(diagnostic=diagnostic, spans=proposal.spans, references=refs, ambiguous=ambiguous)


def legacy(work, binary, key):
    text = load(key)
    name = Path(key).name + ".xdl"
    (work / name).write_text(text)
    raw = success(invoke(work, [binary, name], "--emit", "ir"))
    rust = json.loads(raw)
    original = parse(text)
    for policy in ("context", "reduced"):
        p = parse(text, policy)
        if p.syntax != original.syntax or asdict(p.design) != asdict(original.design):
            raise ValueError(f"{policy}: changed old channel")
    # 8c lowers public fields to local graph wires. Compare their ownership
    # and declaration spans to the original Python channel, without treating
    # the prototype's candidate naming rules as supported Rust syntax.
    fields = {}
    for channel, spec in original.design.channels.items():
        at = dict(line=spec.at.line, column=spec.at.column,
                  end_column=spec.at.column + len(channel))
        for field, kind, domain in spec.outputs():
            signal = rust["signals"][f"{channel}${field}"]
            ty = "bit" if kind == "bit" else f"uint[{kind}]"
            if (signal["domain"], signal["type"], signal["at"]) != (domain, ty, at):
                raise ValueError(f"{key}: wrong owner, type or source of {field}")
            fields[f"{channel}.{field}"] = dict(domain=domain, type=ty, at=at)
    return dict(fields=fields, ir_sha256=sha256(raw.encode()).hexdigest(),
                mixed=mixed(work, binary, name, text),
                statements=sorted(original.syntax, key=lambda x: (x.line, x.column)))


def run(binary, quick):
    with TemporaryDirectory(prefix="xdl-names-") as tmp:
        work = Path(tmp)
        cases = {key: sample(work, binary, key, quick) for key in CASES}
        channels = {key: legacy(work, binary, key) for key in ("storage/event", "storage/async_fifo")}
    return dict(compiler=digest(binary), frozen="be5cfb157fbe", inputs=INPUTS, quick=quick,
                cases=cases, channels=channels)
