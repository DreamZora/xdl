"""Bind editor, external package and physical observations to one unpacked compiler."""

import ast
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
import tarfile
from io import BytesIO

from ..stage74 import digest
from ..stage74.report import require

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
CASES = dict(project="81project", workspace="81editor", debug="90debug",
             hx1k="82t1", mapped="82t2", routed="82t3")
LSP = ("packages", "capture", "reuse", "transport")


def read(path):
    return json.loads(path.read_bytes())


def fingerprint(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def sources(revision=None):
    if revision is not None:
        archive = subprocess.check_output(
            ["git", "archive", revision, "xdl_tools", "experiments/stage90editor"], cwd=ROOT)
        with tarfile.open(fileobj=BytesIO(archive)) as tar:
            return fingerprint({f.name: sha256(tar.extractfile(f).read()).hexdigest()
                                for f in tar if f.isfile() and f.name.endswith(".py")})
    out = {}
    for folder in (ROOT / "xdl_tools", HERE.parent / "stage90editor"):
        for path in sorted(folder.rglob("*.py")):
            out[path.relative_to(ROOT).as_posix()] = digest(path)
    return fingerprint(out)


def expected(compiler, routed_evidence):
    """Reconstruct full expected observations, allowing only build identity and raw route log drift."""
    for key in (compiler, routed_evidence):
        require(re.fullmatch("[0-9a-f]{64}", key), "missing SHA-256")
    data = {name: read(HERE.parent / f"stage{stage}" / "results.json")
            for name, stage in CASES.items()}
    for name, result in data.items():
        if name == "workspace":
            result["compilers"] = [compiler]
        elif name == "mapped":
            result["identity"]["compiler"] = compiler
        else:
            result["compiler"] = compiler
    data["routed"]["evidence"] = routed_evidence
    data["clocks"] = read(HERE.parent / "stage82t1/global_clocks.json")
    return data


def tests(log):
    # A successful interpreter exit by itself allows skipped or missing checks.
    cases = sorted(re.findall(r"^test_\w+ \((experiments\.stage90editor\.test_\S+)\) \.\.\. ok$", log, re.M))
    require(log.strip().endswith("\nOK") and len(set(cases)) == len(cases) == 22
            and re.search(r"^Ran 22 tests in ", log, re.M), "incomplete LSP suite")
    return cases


def lsp_names():
    wanted = []
    for part in LSP:
        module = f"experiments.stage90editor.test_{part}"
        tree = ast.parse((HERE.parent / f"stage90editor/test_{part}.py").read_text())
        for cls in tree.body:
            if isinstance(cls, ast.ClassDef):
                wanted.extend(f"{module}.{cls.name}.{fn.name}" for fn in cls.body
                              if isinstance(fn, ast.FunctionDef) and fn.name.startswith("test_"))
    return sorted(wanted)


def summary(compiler, evidence, cases, records, *, revision=None):
    reference = expected(compiler, evidence)
    require(records.keys() == reference.keys(), "missing observation")
    for name, value in reference.items():
        require(fingerprint(records[name]) == fingerprint(value), name + " replay differs")
    require(lsp_names() == cases and len(cases) == 22, "missing or duplicate LSP checks")
    return dict(compiler=compiler, source_tools=sources(revision), routed_evidence=evidence,
                lsp=cases, observations={k: fingerprint(v) for k, v in records.items()})


def verify(report, compiler, *, revision=None):
    evidence = report["routed_evidence"]
    result = summary(compiler, evidence, report["lsp"], expected(compiler, evidence), revision=revision)
    require(report == result, "changed binary, tools or result")
    return result
