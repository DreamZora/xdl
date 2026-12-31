"""Check record bindings through a public logical library and private dependency."""
import argparse
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from ..axi_lite.replay import simulation
from ..baselines.runner import project
from ..stage6a.oracle import vectors_text
from ..stage7d.measure import digest
from ..stage12d.layouts import run
from ..stage21.cases import case
from ..stage21.emit import template
from .__main__ import CATALOG, ROOT, TOOL


def evaluate(work, compiler, jit):
    spec, fixture, _ = case("Mac2")
    project(work, compiler, spec)
    caller = work / "Mac2.xum"
    source = work / "Mac2.xum.in"
    manifest = work / "math.xum"
    manifest.write_text('library Arithmetic {\n    export Mac1 from "Mac1.xum"\n'
                        '    private Mul8 from "Mul8.xum"\n}\n')
    original = 'import common.math as M\n' + template("Mac2").replace(" = Mac1(", " = M.Mac1(")
    source.write_text(original)
    plan = work / "plan.json"
    plan.write_text((ROOT / "Mac2.json").read_text().replace('"Mac1"', '"common$math$$Mac1"'))
    intent = ROOT / "Mac2.intent.json"
    params = ["--intent", intent, "--compiler", compiler]
    binding = ["--library", f"common.math={manifest}"]
    generate = [*TOOL, "connect", CATALOG, plan, source, *params]
    for flags, top, code in [
        ([], original, "E_IMPORT:"),
        (binding, original.replace("M.Mac1", "M.Mul8", 1), "E_VISIBILITY:"),
    ]:
        source.write_text(top)
        error = run([*generate, *flags], status=1)
        if error.stdout or code not in error.stderr:
            raise ValueError(f"expected {code} with no output, got {error}")
    source.write_text(original)
    caller.write_text(run([*generate, *binding]).stdout)
    report = json.loads(run([*TOOL, "check", CATALOG, plan, caller, *params, *binding]).stdout)
    wiring = json.loads(run([sys.executable, "-m", "xumi_tools.wiring", "check", intent, caller,
                             "--compiler", compiler, *binding]).stdout)
    expected = {str(path): digest(path) for path in work.glob("*.xum")}
    if report["sources"] != expected or wiring["sources"] != expected or len(expected) != 4:
        raise ValueError("missing library manifest, private module or caller")
    (work / "vectors.jsonl").write_text(vectors_text(fixture))
    for binary, engine in ((compiler, "interpreter"), (jit, "orc")):
        simulation(work, [binary, caller, *binding], engine, fixture.vectors)
    return dict(instances=report["instances"], samples=len(fixture.vectors), files=len(expected),
                rejected=["E_IMPORT", "E_VISIBILITY"], engines=["interpreter", "orc"])


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    cli.add_argument("--orc", type=Path, required=True)
    args = cli.parse_args()
    with TemporaryDirectory() as tmp:
        print(json.dumps(evaluate(Path(tmp), args.compiler.resolve(), args.orc.resolve()), indent=2))
