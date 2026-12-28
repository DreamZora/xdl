"""Audit the state change caused by writing the requested output, twice."""

from . import INDEX, LIB, LOCK, MEMBER, PKG, ROOT, create, digest, require
from .driver import lock, options, run


# Label, second root, output name, how the output relates to the input graph.
CASES = [
    ("directory", ROOT, f"{ROOT}/scope", "prefix"),
    ("parent_alias", ROOT, "linked/scope", "prefix"),
    ("missing_root", "missing", "missing", "prefix"),
    ("missing_above_root", "other/empty", "other", "prefix"),
    ("intermediate_link", "redirect", "real", "prefix"),
    ("candidate", ROOT, f"{ROOT}/{INDEX}", "candidate"),
    ("index", ROOT, f"{LIB}/{INDEX}", "input"),
    ("member", ROOT, "user-link.xdl", "input"),
    ("lock", ROOT, LOCK, "input"),
    ("model", ROOT, f"{PKG}/PickCell.v", "input"),
    ("similar", ROOT, f"{ROOT}/scope.out", "unrelated"),
    ("exact", ROOT, f"{ROOT}/scope", "pinned"),
]


def test_output(compiler, work, label, second, name, kind, rc):
    create(work)
    lock(compiler, work)
    (work/"linked").symlink_to(ROOT)
    (work/"user-link.xdl").hardlink_to(work/LIB/MEMBER)
    (work/"redirect").symlink_to("real")
    if kind == "candidate":
        (work/ROOT/"scope").mkdir()
    cmd = [*options(second=second), "--emit", "v"]
    if kind == "pinned":
        cmd += ["--library", f"scope.io={LIB}/{INDEX}"]
    initial = run(compiler, work, *cmd)
    target = work/name
    prior = digest(target) if target.exists() else None
    cmd += ["-o", name]
    statuses = []
    for attempt in range(2):
        result = run(compiler, work, *cmd, success=False)
        require(not result.stdout, label)
        after = digest(target) if target.exists() else None
        if kind in ("unrelated", "pinned") or (kind == "prefix" and rc and attempt == 0):
            require(result.returncode == 0 and not result.stderr and target.read_text() == initial,
                    (label, result.stderr))
        elif kind == "prefix" and rc:
            require(result.returncode == 1 and "E_IO" in result.stderr
                    and "Not a directory" in result.stderr and target.read_text() == initial,
                    (label, result.stderr))
        else:
            reason = {"input": "overwrite", "candidate": "candidate", "prefix": "block"}[kind]
            require(result.returncode == 1 and reason in result.stderr and prior == after,
                    (label, prior, after, result.stderr))
        statuses.append(dict(status=result.returncode, changed=after != prior,
                             error=result.stderr.strip().replace(str(work)+"/", "")))
    if kind == "prefix" and rc:
        target.unlink()
    require(initial == run(compiler, work, *cmd[:-2]), f"changed after recovery: {label}")
    return statuses


def cases(compiler, root, rc):
    return {label: test_output(compiler, root/label, label, second, name, kind, rc)
            for label, second, name, kind in CASES}
