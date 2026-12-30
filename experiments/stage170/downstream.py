"""Linux consumer. Only mount the delivery, native tools and their exact runtime dependencies."""

from functools import cache
from pathlib import Path
from shutil import which
import subprocess

from experiments.stage133bind.sandbox import libs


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
