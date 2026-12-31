"""Check edited, logical and device views against actual source and output bytes."""

import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from xumi_tools.coverage import require
from xumi_tools.project import digest
from ..editor.test_server import LspClient, span
from ..syntax.verify_rtl import run
from . import HERE


TOP = """import bench.cells as A
module Top(in x:uint[2], out y:uint[2]){
    for i in 2 {
        inst u[i] = A.Cell[W = i + 1](d=slice(x,i,0))
    }
    drive y = u[1].q
}"""
CELL = """module Cell[W:pos=1](in d:uint[W],out q:uint[W]){
    drive q=d
}"""


def overlay(compiler):
    c = LspClient()
    c.setUp()
    try:
        top, library, leaf = [c.root/name for name in ("Top.xum", "index.xum", "Cell.xum")]
        top.write_text("module Top(")
        library.write_text('library Parts { export Cell from "Cell.xum" }')
        leaf.write_text(CELL)
        c.start("--library", f"bench.cells={library}", compiler=compiler)
        c.open(top.as_uri(), TOP)
        c.assertEqual(c.diagnostics(top.as_uri(), 1), [])
        c.open(leaf.as_uri(), CELL.replace("drive q=d", "drive q=slice(d,0,0)"))
        issue, = c.diagnostics(leaf.as_uri(), 1)
        c.assertEqual(c.diagnostics(top.as_uri(), 1), [])
        c.assertEqual(issue["code"], "E_TYPE")
        c.assertEqual(issue["data"], dict(instance="Top.u$gen$1", params={"W": 2}))
        c.assertEqual(issue["range"], span(1, 12, 17))
        link, = issue["relatedInformation"]
        c.assertEqual(link["location"], dict(uri=top.as_uri(), range=span(3, 13, 14)))
        c.change(leaf.as_uri(), 2, dict(text=CELL.replace("drive q=d", "drive q=😀")))
        invalid, = c.diagnostics(leaf.as_uri(), 2)
        c.assertEqual((invalid["code"], invalid["range"]), ("E_SYNTAX", span(1, 12, 14)))
        c.assertEqual(c.diagnostics(top.as_uri(), 1), [])
        c.change(leaf.as_uri(), 3, dict(range=span(1, 12, 14), rangeLength=2, text="d"))
        c.assertEqual(c.diagnostics(leaf.as_uri(), 3), [])
        c.assertEqual(c.diagnostics(top.as_uri(), 1), [])
        c.change(leaf.as_uri(), 2, dict(text="module Cell("))
        c.rejected()
        where = c.request("textDocument/definition", textDocument=dict(uri=top.as_uri()),
                          position=dict(line=3, character=23))
        c.assertEqual(where, dict(uri=leaf.as_uri(), range=span(0, 7, 11)))
        c.assertEqual((top.read_text(), leaf.read_text()), ("module Top(", CELL))
        c.shutdown()
        return dict(issue=issue["data"], specialization=issue["range"], utf16=invalid["range"],
                    caller=link["location"]["range"], definition=where["range"])
    finally:
        c.doCleanups()


def token(text, location):
    return text.splitlines()[location["line"]-1][location["column"]-1:location["end_column"]-1]


def chase(compiler, root, legacy):
    work = root/"Bank"
    shutil.copytree(HERE.parents[1]/"examples/stage54bind", work)
    cmd = [compiler, "Bank.xum", "--extension", "local"]
    bound = [*cmd, "--device", "lab"]
    source = (work/"Bank.xum").read_text()
    for name in ("ir", "netmap"):
        (work/name).write_text(run(work, *cmd, "--emit", name))
    run(work, *bound, "--sim", "short.jsonl")
    rows = [json.loads(line) for line in (work/"short.jsonl").read_text().splitlines()]
    rows[2]["expect"]["q_r"] = 0
    (work/"bad.jsonl").write_text("".join(json.dumps(row)+"\n" for row in rows))
    result = subprocess.run([*bound, "--sim", "bad.jsonl"], cwd=work, capture_output=True,
                            text=True, timeout=15)
    message = "Bank.xum:15:27: E_MISMATCH: sample 3 phase=after signal=q_r expected=0 actual=1"
    require(result.returncode and message in result.stderr, result.stderr)
    (work/"error").write_text(result.stderr)
    raw = subprocess.check_output([sys.executable, "-m", "xumi_tools", "trace", work/"ir",
                                   "--netmap", work/"netmap", "--mismatch", work/"error", "--json"],
                                  timeout=15)
    trace = json.loads(raw)
    paths = [row["path"] for row in trace["rows"]]
    require(paths[:4] == ["Bank.q_r", "Bank.right.q", "Bank.right.stage.q", "Bank.right.stage.stored"]
            and "Bank.d_r" in paths and "Bank.d_l" not in paths, paths)
    driver = trace["rows"][0]["driver"]
    require(driver["file"] == "Bank.xum" and (driver["line"], driver["column"]) == (15, 27)
            and token(source, driver) == "q", driver)
    report = json.loads(run(work, *bound, "--emit", "binding"))
    record = report["instances"]["Bank.right.stage"]
    require(record["physical"] == "Bank.right.stage.physical", record)
    definition = report["definitions"][record["definition"]]
    require(definition["pins"]["D"] == "data" and definition["pins"]["Q"] == "q", definition)
    require(token(Path(record["source"]).read_text(), record["call"]) == "stage", record)
    coordinates = {}
    for lang, key in [("v", "rtl_line"), ("sv", "sv_line")]:
        logical = run(work, *cmd, "--emit", lang)
        physical = run(work, *bound, "--emit", lang)
        file = work / ("bound."+lang)
        file.write_text(physical)
        require(report["sha256"][file.name] == digest(file), file)
        line = physical.splitlines()[record[key]-1]
        require("LabReg physical(" in line and ".D(data)" in line and ".Q(q)" in line, line)
        require("assign q_r = right$q;  // xumi:15:27" in physical, lang)
        for site in report["instances"].values():
            require(("bound_connections" in site) != legacy, "wrong binding view")
            for port, ref in site["connections"].items():
                require(token(logical, ref[lang]) == ref[lang]["name"], (port, ref))
                if not legacy:
                    pin = site["bound_connections"][port][lang]
                    require(token(physical, pin) == pin["name"] == ref[lang]["name"], (port, pin))
        require(token(physical, record["connections"]["data"][lang]) != "data", "stale row not detected")
        coordinates[lang] = dict(logical=record["connections"]["data"][lang]["line"],
                                 bound=None if legacy else record["bound_connections"]["data"][lang]["line"],
                                 physical=record[key])
    return dict(mismatch=message, source=driver, paths=paths[:4], coordinates=coordinates,
                bound_rtl=report["sha256"])


def check(compiler, legacy=False):
    with TemporaryDirectory() as root:
        return dict(overlay=overlay(compiler), trace=chase(compiler, Path(root), legacy))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--legacy", action="store_true", help="require pre-F46 output")
    args = parser.parse_args()
    print(json.dumps(check(args.compiler.resolve(strict=True), args.legacy), indent=2))
