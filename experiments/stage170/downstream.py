"""Linux consumer. Only mount the delivery, native tools and their exact runtime dependencies."""

from functools import cache
import json
import re
from pathlib import Path
from shutil import which
import subprocess

from experiments.stage133bind.sandbox import libs
from experiments.stage7a.runner import check_ports
from experiments.stage13.hardware import logic
from experiments.stage92.mask.replay import FORMATS


@cache
def consumer():
    native = {f"/usr/bin/{name}": Path(which(name)).resolve(strict=True)
              for name in ("iverilog", "vvp", "yosys", "sha256sum")}
    ivl = Path("/usr/lib/x86_64-linux-gnu/ivl")
    base = native["/usr/bin/iverilog"].parents[1] / ivl.relative_to("/usr")
    # The Icarus driver uses sh to pipe its preprocessor into ivl.
    native["/bin/sh"] = Path("/bin/sh")
    for name in ("ivl", "ivlpp", "vvp.tgt", "null.tgt", "system.vpi", "v2005_math.vpi",
                 "v2009.vpi", "va_math.vpi", "vhdl_sys.vpi", "vhdl_textio.vpi"):
        native[ivl / name] = base / name
    args = ["bwrap", "--die-with-parent", "--unshare-all", "--clearenv",
            "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp", *libs(native.values())]
    for name in ("vvp.conf", "null.conf"):
        native[ivl / name] = base / name
    # Do not mount all of Yosys's data directory, which also contains Python scripts.
    table = Path("/usr/share/yosys/techmap.v")
    native[table] = native["/usr/bin/yosys"].parents[1] / table.relative_to("/usr")
    for dest, src in native.items():
        args.extend(("--ro-bind", src.resolve(strict=True), dest))
    return args


def run(work, tool, *args, fail=False):
    cmd = [*consumer(), "--bind", Path(work).resolve(strict=True), "/package",
           "--chdir", "/package", "/usr/bin/" + tool, *args]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
    if (result.returncode != 0) != fail or result.returncode < 0:
        raise ValueError((tool, args, result.returncode, result.stderr[:800], result.stdout[:800]))
    return result.stdout + result.stderr if fail else result.stdout


def synthesize(work, source, fmt, top, inputs, outputs):
    """Translate to plain Verilog, then flatten without ABC and inspect the real ports."""
    if not re.fullmatch(r"[A-Za-z0-9_. ]+", source) or not re.fullmatch(r"[A-Za-z0-9_]+", top):
        raise ValueError((source, top))
    run(work, "yosys", "-q", "-p",
        f"{FORMATS[fmt]} {source}; hierarchy -check -top {top}; proc; check -assert; "
        "write_verilog -noattr before.v; synth -flatten -noabc; scc -expect 0; check -assert; "
        "write_verilog -noattr mapped.v; write_json mapped.json")
    net = json.loads((work / "mapped.json").read_text())["modules"][top]
    check_ports(net, inputs, outputs)
    return logic(net)
