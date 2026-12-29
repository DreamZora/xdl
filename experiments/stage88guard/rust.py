"""Reproduce the two failures and check the guarded implementation in disposable test trees."""
import argparse
from pathlib import Path
import shutil
import subprocess

from ..stage74.report import require
from ..stage88generate.probe import insert
from ..stage88verify.build import REV
from . import HERE, SOURCES
from .build import source


def prepare(root, role):
    tree = root / ("test-" + role)
    tree.mkdir()
    with subprocess.Popen(["git", "archive", REV], stdout=subprocess.PIPE) as archive:
        subprocess.run(["tar", "-xC", tree], stdin=archive.stdout, check=True)
        require(not archive.wait(), "archive failed")
    for path in (root / role / "src").rglob("*.rs"):
        shutil.copyfile(path, tree / path.relative_to(root / role))
    require(source(tree) == SOURCES[role], "wrong test tree")
    shutil.copyfile(HERE / "guard_api.rs", tree / "tests/guard_api.rs")
    shutil.copyfile(HERE / "guard_injected.rs", tree / "src/rtlil/guard_injected.rs")
    path = tree / "src/rtlil.rs"
    insert(path, "mod logic;", "#[cfg(test)]\nmod guard_injected;\nmod logic;")
    marker = "    let value = match previous {"
    insert(path, marker, "    #[cfg(test)]\n    let row = guard_injected::drift(target, table, row);\n" + marker)
    return tree


def run(root, role):
    tree = prepare(root, role)

    def step(name, cmd, expected=0):
        log = root / (role + "-" + name + ".log")
        with log.open("xb") as handle:
            proc = subprocess.run(cmd, cwd=tree, stdout=handle, stderr=subprocess.STDOUT, timeout=240)
        require(proc.returncode == expected, (log, proc.returncode))

    opts = ["--offline", "--locked", "-j4"]
    step("guard", ["cargo", "test", *opts, "--no-fail-fast", "--lib", "--test", "guard_api",
                   "--", "guard_", "--nocapture", "--test-threads=1"], 101 if role == "A" else 0)
    if role == "B":
        step("fmt", ["cargo", "fmt", "--check"])
        step("lint", ["cargo", "clippy", *opts, "--all-targets", "--", "-D", "warnings"])
        step("all", ["cargo", "test", *opts, "--all-targets"])


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    cli.add_argument("role", choices=["A", "B"])
    args = cli.parse_args()
    run(args.root.resolve(), args.role)
