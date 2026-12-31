"""Validate compiler-specific cache identities before comparing project reports."""
from copy import deepcopy

from xumi_tools.coverage import require
from xumi_tools.project import build, digest, encoded, resolve
from ..stage86edits import RC2, sha


def collect(folder, cache, baseline, candidate):
    manifest = folder / "xdl.toml"
    lock = digest(folder / "xdl.lock")
    units = resolve(manifest, compiler=baseline).units()
    inputs = {k: [u.records(compiler_only=True), u.target] for k, u in units.items()}
    builds = []
    for exe in (baseline, candidate, baseline, candidate):
        item = build(manifest, exe, locked=True, cache=cache)
        require(lock == digest(folder / "xdl.lock"), "compiler switch modified lock")
        builds.append(item)
    require(all(b.artifacts == builds[0].artifacts for b in builds), "switched output mismatch")
    return dict(inputs=inputs, lock=lock, rows=[b.report for b in builds])


def verify(case, compiler, project):
    """Bind both report hashes to actual inputs, checking every other field unchanged."""
    require(compiler != RC2 and case["lock"] == project["lock"], "unexpected lock or compiler")
    inputs = case["inputs"]
    require(set(inputs) == {"arb", "tx", "@root"}, "wrong project closure")
    reports, content = [], []
    for i, (raw, exe) in enumerate(zip(case["rows"], (RC2, compiler, RC2, compiler), strict=True)):
        report = deepcopy(raw)
        require(report["compiler_sha256"] == exe, "compiler identity mismatch")
        units = report["units"]
        require(units.keys() == inputs.keys(), "unit set mismatch")
        for name, unit in units.items():
            records, target = inputs[name]
            expected = sha(encoded(["xdl-unit-v1", exe, False, name, records, target]))
            require(unit["key"] == expected, "unit key mismatch")
            require(unit.pop("state") == ("rebuilt" if i < 2 else "reused"), "cache isolation")
        reports.append(sha(encoded(report)))
        del report["compiler_sha256"]
        for unit in units.values():
            del unit["key"]
        content.append(report)
    require(reports[0] == reports[2] == project["build"] and reports[1] == reports[3],
            "original or repeated build mismatch")
    require(all(item == content[0] for item in content), "unexpected report change")
    return reports[1]


def expected_serial(frozen, cases, compiler):
    require(set(cases) == {"initial", "modified"}, "wrong serial inputs")
    current = deepcopy(frozen)
    seq = current["sequence"]
    first, modified = seq["initial"]["project"], seq["edits"]["modified"]["project"]
    require(seq["disabled"]["project"]["build"] == modified["build"], "changed compatible design")
    first["build"] = verify(cases["initial"], compiler, first)
    modified["build"] = verify(cases["modified"], compiler, modified)
    seq["disabled"]["project"]["build"] = modified["build"]
    return current
