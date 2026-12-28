"""Select a committed tree independently of the trial archive being tested."""
import subprocess
import tomllib


def revision(ref):
    return subprocess.check_output(
        ["git", "rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}"],
        text=True,
    ).strip()


def contents(commit, path):
    return subprocess.check_output(["git", "show", f"{commit}:{path}"])


def cargo(commit):
    return tomllib.loads(contents(commit, "Cargo.toml").decode("utf-8"))
