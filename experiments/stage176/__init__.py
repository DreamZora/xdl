"""Isolated checks for first-draft Xumi context."""
import subprocess

from experiments.stage78lang import require


def invoke(cmd, *args, code=0, stdin=None):
    result = subprocess.run([*cmd, *args], input=stdin, text=True, capture_output=True, timeout=75)
    require(result.returncode == code, (args, result.returncode, result.stderr, result.stdout[:600]))
    return result
