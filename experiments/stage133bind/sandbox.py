"""Host-only bwrap mounts for xumi and explicitly requested Debian Icarus tools."""
from pathlib import Path
import subprocess


def libs(paths):
    """Bind just the runtime libraries of trusted ELF tools, never a host tree."""
    files = {}
    for path in paths:
        run = subprocess.run(["ldd", path], text=True, capture_output=True,
                             env={"LC_ALL": "C"}, timeout=10)
        deps = run.stdout + run.stderr
        if "not a dynamic executable" in deps or "statically linked" in deps:
            continue
        if run.returncode or "not found" in deps or "python" in deps.lower():
            raise ValueError(f"{path}: unexpected runtime dependencies: {deps}")
        for line in deps.splitlines():
            entry = line.split("=>")[-1].strip().split(" (")[0]
            if entry.startswith("/"):
                file = Path(entry)
                if ".so" not in file.name:
                    raise ValueError(f"unexpected library {entry}")
                files[file] = file.resolve(strict=True)
    return [arg for dest, src in files.items() for arg in ("--ro-bind", src, dest)]


def isolate(xumi, work, *, iverilog=None, vvp=None):
    """Mount the input/output directory as /work; return the prefix before the command."""
    xumi = Path(xumi).resolve(strict=True)
    cmd = ["bwrap", "--unshare-all", "--die-with-parent", "--clearenv",
           "--ro-bind", xumi, "/xumi", "--bind", Path(work).resolve(strict=True), "/work",
           "--chdir", "/work", "--tmpfs", "/tmp"]
    binaries = [xumi]
    if iverilog is not None or vvp is not None:
        iv, runtime = (Path(path).resolve(strict=True) for path in (iverilog, vvp))
        base = iv.parent.parent / "lib/x86_64-linux-gnu/ivl"
        # Icarus uses /bin/sh to pipe ivlpp into ivl. The driver and vvp resolve
        # the installation from /proc/self/exe, not the host's PATH.
        cmd += ["--proc", "/proc", "--dev", "/dev", "--ro-bind", "/bin/sh", "/bin/sh",
                "--ro-bind", iv, "/usr/bin/iverilog", "--ro-bind", runtime, "/usr/bin/vvp"]
        binaries += [iv, runtime, "/bin/sh"]
        for name in ("ivl", "ivlpp", "vvp.tgt", "vvp.conf", "null.tgt", "null.conf",
                     "system.vpi", "vhdl_sys.vpi", "vhdl_textio.vpi", "v2005_math.vpi",
                     "v2009.vpi", "va_math.vpi"):
            cmd += ["--ro-bind", base / name, f"/usr/lib/x86_64-linux-gnu/ivl/{name}"]
            if not name.endswith(".conf"):
                binaries.append(base / name)
    return cmd + libs(binaries)
