"""Build frozen XDL revisions in isolation. Never rebase the submitted patch."""
import json
from pathlib import Path
from subprocess import run
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[3]
TARGET = ROOT / "target/round3/scaling"
CURRENT = "fc9021bb3dd72d5da090e44d240026633a7d4941199449e01ab1fbe08afd6b85"
PUBLIC = "f9ac24cc7581e9f9f94f2943baaccdf348677537ef604cc94a03ed03660127ce"


def executable(name):
    return TARGET / name / "release/xdl"


def build(directory, name, orc):
    args = ["cargo", "build", "--locked", "--release", "--bin", "xdl", "--target-dir", TARGET / name]
    if orc:
        args.extend(["--features", "llvm-orc"])
    run(args, cwd=directory, check=True)


def main():
    TARGET.mkdir(exist_ok=True, parents=True)
    for revision in (CURRENT, PUBLIC):
        with TemporaryDirectory() as t:
            base = Path(t)
            result = run(["git", "archive", revision, "src", "examples", "tests", "Cargo.toml", "Cargo.lock", "build.rs",
                          "experiments/round2/widths/front.patch"], cwd=ROOT, capture_output=True, check=True)
            run(["tar", "xf", "-"], input=result.stdout, cwd=base, check=True)
            patch = base / "experiments/round2/widths/front.patch"
            if patch.read_bytes() != (ROOT / "experiments/round2/widths/front.patch").read_bytes():
                raise ValueError("patch changed")
            if revision == PUBLIC:
                build(base, "public", False)
            p = run(["git", "apply", "--whitespace=error-all", patch], cwd=base, text=True, capture_output=True)
            if revision == CURRENT:
                if p.returncode != 1 or "src/elab.rs: patch does not apply" not in p.stderr:
                    raise ValueError(f"unexpected first migration outcome {p.returncode} {p.stderr}")
                info = dict(revision=revision, status=p.returncode, error=p.stderr.splitlines())
                (TARGET / "first.json").write_text(json.dumps(info, indent=2)+"\n")
                build(base, "current", False)
                build(base, "current-orc", True)
            else:
                p.check_returncode()
                build(base, "trial", False)
                build(base, "trial-orc", True)


if __name__ == "__main__":
    main()
