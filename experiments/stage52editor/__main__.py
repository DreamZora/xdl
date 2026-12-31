"""Check the editor against a native compiler without altering any source fixture."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from xumi_tools.editor.navigation import Index, navigate
from xumi_tools.editor.rename import rename
from xumi_tools.editor.server import Server
from xumi_tools.editor.syntax import TOKEN, format_text
from xumi_tools.editor.text import Document
from xumi_tools.project import digest, encoded
from ..stage6a.oracle import vectors_text, verify_trace
from ..stage13.cases import Case
from ..stage45fmt.__main__ import TARGETS, normalize, require
from ..stage52public import cases
from .test_layout import FUNCTION, PUBLIC


def replay(compiler, work, case):
    request = dict(version=1, top="Input.xum", params=case.params, emit=TARGETS,
                   no_source_comments=True, sim="inputs.jsonl")
    raw = subprocess.run([compiler, "--session-v1"], cwd=work, input=json.dumps(request)+"\n",
                         text=True, capture_output=True, timeout=30)
    reply = json.loads(raw.stdout)
    require(raw.returncode == 0 and reply["ok"] and reply["top"] == case.name,
            reply.get("diagnostic", raw.stderr))
    require(set(reply["artifacts"]) == set(TARGETS), "missing artifact")
    verify_trace(case, "\n".join(json.dumps(row) for row in reply["trace"]))
    return {**reply["artifacts"], "trace": reply["trace"]}


def roundtrip(compiler, work, case):
    source = work / "Input.xum"
    if case.name == "Pick":
        original = FUNCTION
    else:
        text = (PUBLIC / f"{case.name}.xum").read_text()
        original = "\n".join(line.lstrip() for line in text.split("\n"))
    source.write_text(original)
    vectors = work / "inputs.jsonl"
    vectors.write_text(vectors_text(case))
    before = replay(compiler, work, case)
    command = [sys.executable, "-m", "xumi_tools", "editor", "fmt", "--compiler", compiler,
               "--write", source]
    subprocess.run(command, check=True, timeout=30)
    final = source.read_text()
    require(final != original and final == format_text(original), f"wrong formatting: {case.key}")
    require(TOKEN.findall(final) == TOKEN.findall(original), f"token changes: {case.key}")
    subprocess.run(command, check=True, timeout=30)
    require(source.read_text() == final, f"second write differs: {case.key}")
    after = replay(compiler, work, case)
    require(before["ir"] != after["ir"] and normalize(before) == normalize(after),
            f"behavior or artifacts changed: {case.key}")
    return dict(samples=len(case.vectors), inputs=digest(vectors), formatted=digest(source),
                artifacts={k: sha256(encoded(normalize(v))).hexdigest() for k, v in after.items()})


def generated(compiler, work, extra=""):
    top, library, cell = [work / name for name in ("Top.xum", "lib.xum", "Cell.xum")]
    top.write_text(f"""import bench.cells as A
module Top(in x:bit, out y:bit){{
    for r in 2 {{
        for c in 2 {{
            inst u[r][c] = A.Cell(d=x)
        }}
    }}
    {extra}
    drive y = u[1][1].q
}}""")
    library.write_text('library Cells {export Cell from "Cell.xum"}')
    cell.write_text('module Cell(in d:bit,out q:bit){drive q=d}')
    server = Server(compiler, libraries={"bench.cells": library})
    server.versioned = server.transactional = True
    original = {p: p.read_text() for p in (top, library, cell)}
    server.docs = {p: Document(p.as_uri(), 1, text) for p, text in original.items()}
    edges = Index(server, top, server.docs).edges
    expected = {f"u$gen${r}${c}" for r in range(2) for c in range(2)}
    require({key[-1] for key in edges} == expected and len(edges) == 4, edges)
    result = {}
    for name, new, owner, uses in (("Cell", "Other", cell, 3), ("A", "B", top, 2)):
        position = dict(line=4, character=original[top].splitlines()[4].index(name))
        params = dict(textDocument=dict(uri=top.as_uri()), position=position)
        definition = navigate(server, "textDocument/definition", top, params)
        require(definition["uri"] == owner.as_uri(), definition)
        refs = navigate(server, "textDocument/references", top,
                        dict(params, context=dict(includeDeclaration=True)))
        require(len(refs) == uses, refs)
        try:
            ready = rename(server, "textDocument/prepareRename", top, params, 1 << 18)
            require(ready["placeholder"] == name, ready)
            preview = rename(server, "textDocument/rename", top, dict(params, newName=new), 1 << 18)
        except ValueError as exc:
            if not extra or "unchecked potential reference" not in str(exc):
                raise
            result[name] = "unchecked"
        else:
            edits = preview["documentChanges"]
            require(not extra and sum(len(d["edits"]) for d in edits) == uses, edits)
            require(all(d["textDocument"]["version"] == 1 and
                        all(e["newText"] == new for e in d["edits"]) for d in edits), edits)
            result[name] = uses
    require(all(p.read_text() == server.docs[p].text == text for p, text in original.items()),
            "rename preview modified a source")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--functions-only", action="store_true")
    group.add_argument("--generate-only", action="store_true")
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    compiler = args.compiler.resolve(strict=True)
    report = dict(compiler=digest(compiler), cases={}, templates={})
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        if not args.generate_only:
            pick = Case("Pick", {}, {"a": 3, "b": 3}, {"y": 3},
                        [(dict(a=a, b=b), dict(y=max(a, b))) for a in range(8) for b in range(8)])
            report["cases"][pick.key] = roundtrip(compiler, work, pick)
            if not args.functions_only:
                for case, _ in cases():
                    report["cases"][case.key] = roundtrip(compiler, work, case)
        if not args.functions_only:
            for label, extra in (("active", ""), ("branch", "if 0 == 1 { inst w = A.Cell(d=x) }"),
                                 ("empty", "for i in 0 { inst w[i] = A.Cell(d=x) }"),
                                 ("capture", "if 0 == 1 { inst w = B.Other(d=x) }")):
                report["templates"][label] = generated(compiler, work, extra)
    if args.compare:
        expected = json.loads(Path(__file__).with_name("results.json").read_bytes())
        require(report == dict(expected, compiler=report["compiler"]), "editor replay differs")
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
