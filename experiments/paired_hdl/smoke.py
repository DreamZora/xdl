"""Exercise the harness with the already published sampling-history example only."""
from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from ..hdl_history.__main__ import CASES, HERE, MUTATIONS, samples
from .contracts import prepare
from .hardware import FILES, tools
from .session import collect
from .__main__ import replay


def bench(width, extra, tag):
    lines = ["module tb;", "reg clk=0, rst, en, valid, flush;",
             f"reg [{width - 1}:0] data; wire [{width}:0] frame;",
             "Trial dut(.*);", "initial begin"]
    for i, row in enumerate(samples(width, extra, tag)):
        lines.append(" ".join(f"{k} = {width if k == 'data' else 1}'d{v};"
                              for k, v in row["inputs"].items()))
        for key, tick in [("before", "#1;"), ("expect", "clk=1; #1;")]:
            lines.append(tick)
            if key in row:
                expect = row[key]["frame"]
                lines.append(f'if(frame !== {width + 1}\'d{expect}) $fatal(1,"{i} {key}: '
                             f'expected {expect} got %h",frame);')
        lines.append("clk=0; #1;")
    return "\n".join(lines + ['$display("PASS"); $finish; end endmodule', ''])


def history(directory):
    directory.mkdir(parents=True)
    for stage in ("start", "solution", "mutant"):
        (directory / stage).mkdir()
    for lang, (original, condition, flip) in MUTATIONS.items():
        name = FILES[lang]
        folder = HERE if lang == "xumi" else HERE / lang
        source = (folder / original).read_text().split("object Generate")[0]
        line, = [s for s in source.splitlines() if condition in s]
        solution = source.replace(line, "// BEGIN order\n" + line + "\n// END order")
        (directory / "solution" / name).write_text(solution)
        (directory / "start" / name).write_text(solution.replace(condition, flip))
        flag = "TAG_MSB" if lang in ("xumi", "veryl") else "tagMsb"
        mismatch = condition.replace(flag, "true")
        (directory / "mutant" / name).write_text(solution.replace(condition, mismatch))
    (directory / "task.md").write_text((HERE / "README.md").read_text().split("## 复测")[0])
    cases = []
    for label, args in CASES.items():
        name = "public.sv" if label == "base" else f"hidden_{label}.sv"
        state = (args[0] + 1) * (args[1] + 1)
        cases.append(dict(tb=name, params=dict(zip(("W", "EXTRA", "TAG_MSB"), args)),
                          state=[state, state]))
        (directory / name).write_text(bench(*args))
    (directory / "case.json").write_text(json.dumps(dict(kind="fix", cases=cases)))


def exercise(root, origin, job):
    directory = root / job["id"]
    name = FILES[job["lang"]]
    draft = directory / "draft" / name

    def call(*args):
        return subprocess.check_output([sys.executable, "-B", "trial.py", *args],
                                       cwd=directory, text=True)

    assert "// BEGIN order" in call("open")
    assert "module tb;" in call("more", "public.sv")
    assert "// END order" in call("more", "source")
    if job["lang"] == "xumi":
        draft.write_text(draft.read_text() + "\n")
        assert "只能改标记" in call("submit")
    if job["lang"] == "spinal":
        assert "未通过" in call("submit")
    layer = "mutant" if job["lang"] == "chisel" else "solution"
    shutil.copyfile(origin / layer / name, draft)
    assert call("submit").startswith("通过，")
    assert "结束" in call("submit")


def run(xumi, cache, work):
    suite = work / "suite"
    folder = suite / "published" / "history"
    history(folder)
    root, out = work / "packets", work / "archive"
    prepare(xumi, cache, suite, root, 4, practice=True)
    jobs = json.loads((root / "manifest.json").read_text())["jobs"]
    prefix = [sys.executable, "-B", "-m", "experiments.paired_hdl"]
    with subprocess.Popen([*prefix, "serve", root], stdout=subprocess.PIPE, text=True) as service:
        if service.stdout.readline().strip() != "ready 4":
            raise ValueError("judge was not ready")
        try:
            with ThreadPoolExecutor(4) as pool:
                list(pool.map(lambda job: exercise(root, folder, job), jobs))
        finally:
            subprocess.run([*prefix, "finish", root], check=True)
        if service.wait():
            raise ValueError("judge exited before scoring")
    result = collect(root, out)["by_language"]
    assert result["xumi"]["scope_errors"] == 1 and result["xumi"]["completed"] == 1
    assert result["chisel"]["false_accept"] == 1
    assert result["spinal"]["corrections"] == 1 and result["spinal"]["completed"] == 1
    assert result["veryl"]["first_verified"] == 1
    replay(tools(xumi, cache), suite, out, 4)
    print("passed: scripted protocol rehearsal only (no independent sessions)")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--cache", type=Path, default=Path("target/stage94"))
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        run(args.compiler, args.cache, Path(tmp))
