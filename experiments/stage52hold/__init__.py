"""Independent holdout. The first runs and reruns have separate compiler identities."""
from hashlib import sha256
import json
from pathlib import Path
from subprocess import run

from ..stage39c import Design, require
from .oracle import CASES, rows

HERE = Path(__file__).resolve().parent
STYLES = ("ordinary", "native")


def digest(data):
    return sha256(data).hexdigest()


def case_name(top, params):
    return "-".join((top, *map(str, params)))


def design(top, params):
    w = params[-1]
    if top == "Peak":
        n = params[0]
        return Design(top, "PairMax", dict(rst=1, flush=1, src_valid=1, src_values=n*w,
                                           src_limit=w, src_tag=3, dst_ready=1),
                      dict(src_ready=1, dst_valid=1, dst_report=w+4, dst_bypass=1),
                      "src_values", "dst_report")
    return Design(top, "", dict(rst=1, cmd_valid=1, cmd_negative=1, cmd_mask=w, inhibit=w, trip=w),
                  dict(cmd_ready=1, lines=2*w, running=1, state_code=2), "cmd_mask", "lines")


def command(compiler, top, params):
    cmd = [compiler, top+".xum"]
    if top == "Peak":
        cmd.extend(["--lib", "PairMax.xum", "-P", f"N={params[0]}"])
    return [*cmd, "-P", f"W={params[-1]}"]


def vectors(top, params):
    return "".join(json.dumps(row, sort_keys=True)+"\n" for row in rows(top, params)).encode()


def replay(path, compiler, top, params, engine):
    stim = vectors(top, params)
    cmd = command(compiler, top, params)+["--sim", "-", "--batch-size", "64", "--engine", engine]
    proc = run(cmd, cwd=path, input=stim, capture_output=True, timeout=30)
    record = dict(exit=proc.returncode, diagnostic=proc.stderr.decode().strip(),
                  vectors=digest(stim), trace=digest(proc.stdout), samples=proc.stdout.count(b"\n")-1)
    if not proc.returncode:
        count = len(stim.splitlines())
        require(record["samples"] == count and not record["diagnostic"], record)
        actual = json.loads(proc.stdout.splitlines()[-1])
        require(actual == dict(status="ok", samples=count, checked=count, engine=engine), actual)
    else:
        record["samples"] = len(proc.stdout.splitlines())
    return record
