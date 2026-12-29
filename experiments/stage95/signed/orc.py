"""Optional ORC replay: the same original rows, never a substitute for the interpreter."""
import json
import subprocess

from .check import ROOT, MAC, cases, cli, equal, control

JIT = ROOT / "target/stage95signed/jit/release/xdl"


def replay(top, params, rows, *, unsupported=False):
    _, *args = cli("typed", top, params)
    cmd = [JIT, *args, "--engine", "orc", "--sim", "-"]
    encoded = []
    for inputs, before, output in rows:
        item = dict(inputs=inputs, expect=output)
        if before is not None:
            item["before"] = before
        encoded.append(json.dumps(item) + "\n")
    res = subprocess.run(cmd, cwd=ROOT, text=True, input="".join(encoded),
                         capture_output=True, timeout=60)
    if unsupported:
        equal(res.returncode, 1, cmd)
        equal("E_TARGET" in res.stderr and "128" in res.stderr, True, res.stderr)
        equal(res.stdout, "", cmd)
        print(top, params, "rejected:", res.stderr.strip())
        return
    equal(res.returncode, 0, res.stderr)
    lines = res.stdout.splitlines()
    trailer = json.loads(lines.pop())
    equal((trailer["engine"], trailer["checked"], trailer["samples"], trailer["status"]),
          ("orc", len(rows), len(rows), "ok"), trailer)
    equal(len(lines), len(rows), cmd)
    print(top, params, len(rows))


if __name__ == "__main__":
    for w in 1, 3, 17, 65, 129:
        replay("Control", {"W": w}, control(w)[2], unsupported=w > 128)
    for key, p in MAC.items():
        replay("Trial", dict(zip("WSL", p)), list(cases(key)))
