"""Check native generation in an empty namespace, then consume its actual artifacts."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from experiments.iteration.standalone import RUNTIME, isolated_run
from experiments.stage6a.oracle import vectors_text, verify_trace
from experiments.stage72 import require
from experiments.stage97.protocols.apb.__main__ import hardware
from experiments.stage123 import __main__ as recorder
from experiments.stage123.bus import __main__ as bus
from experiments.stage123.hold import __main__ as meter
from experiments.stage123.host import __main__ as host
from xumi_tools.regmap.__main__ import generate as legacy


def generate(exe, source, root, error=None):
    # The generic standalone reader mounts its project read-only. Publish into a
    # separate writable directory with only the original table mounted as input.
    args = ["bwrap", "--unshare-all", "--die-with-parent", "--clearenv"]
    for lib in RUNTIME:
        dest = "/lib64" if lib.startswith("ld-") else "/lib/x86_64-linux-gnu"
        path = Path("/lib/x86_64-linux-gnu") / lib
        args.extend(["--ro-bind", path.resolve(strict=True), f"{dest}/{lib}"])
    args.extend(["--ro-bind", exe, "/xumi", "--ro-bind", source, "/register 表.toml",
                 "--bind", root, "/work", "--chdir", "/work",
                 "/xumi", "regmap", "/register 表.toml", "--out", "generated"])
    p = subprocess.run(args, capture_output=True, text=True, timeout=30)
    if error:
        require(p.returncode == 1 and not p.stdout and p.stderr.startswith("E_REGMAP:")
                and error in p.stderr, (error, p))
    else:
        require(p.returncode == 0 and not p.stderr and not p.stdout, p)


def files(folder):
    return {p.name: p.read_bytes() for p in folder.iterdir()}


def bank(exe, root, name, text, count):
    root.mkdir()
    source = root / "register.toml"
    work = root / "work"
    work.mkdir()
    out = work / "generated"
    if name == "panel":
        source.write_text(text.replace("0x04", "0x08"))
        generate(exe, source, work, "register[2].offset: 0x8 overlaps register[1]")
        require(not any(work.iterdir()), "output on overlap")
        # Fail on the last file, .jsonl, after all shorter names fit.
        source.write_text(text.replace('"panel"', '"' + "a" * 250 + '"'))
        generate(exe, source, work, "File name too long")
        require(not any(work.iterdir()), "partial publication after write failure")
        out.mkdir()
    source.write_text(text)
    generate(exe, source, work)
    expected = {f"{name}.{suffix}" for suffix in ("xum", "h", "rs", "md", "jsonl")}
    produced = files(out)
    require(set(produced) == expected, sorted(produced))
    generate(exe, source, work, "expected a new or empty output directory")
    require(files(out) == produced, "nonempty output changed")
    # Only the host has Python. Neither the old outputs nor their directory
    # are visible to the new executable.
    legacy(source, root / "legacy")
    reference = files(root / "legacy")
    for file in sorted(expected):
        require(produced[file] == reference[file], f"{root.name}: mismatch in {file}")
    run = isolated_run(out, exe)
    trace = run(f"{name}.xum", "--sim", f"{name}.jsonl")
    require(json.loads(trace.splitlines()[-1]) == dict(samples=count, checked=count,
                                                       engine="interpreter", status="ok"), name)
    return out


def panels(exe, root):
    source = (recorder.HERE / "panel.toml").read_text()
    moved = source.replace("offset = 0x00", "offset = 0x10").replace("width = 12", "width = 9", 1)
    original = bank(exe, root / "panel", "panel", source, 20)
    revised = bank(exe, root / "moved", "panel", moved, 20)
    reports = {}
    for stage, base, offset, mask in (("original", original, 0, 0xfff), ("moved", revised, 16, 0x1ff)):
        for program in host.clients(base):
            observed = host.round_trip(exe, base, program, offset, mask)
            require(reports.setdefault(stage, observed) == observed, (stage, program))
            if stage == "moved":
                _, old_writes = host.software(original / program.name, 0, 0xfff)
                _, failed = host.run_panel(exe, revised, [
                    host.access(rst=1, req=0), host.access(*old_writes[0])])
                require(failed["before"]["err"] == failed["before"]["ack"] == 1
                        and failed["after"]["q_gain"] == 0x123, (program, failed))

    work = original.parent
    shutil.copytree(bus.HERE / "lib", work / "lib")
    return dict(clients=reports, apb=bus.run(work, exe, False), axi_lite=bus.run(work, exe, True))


def independent(exe, root):
    text = (recorder.HERE / "capture.toml").read_text()
    out = bank(exe, root / "capture", "capture", text, 20)
    case = SimpleNamespace(vectors=recorder.capture())
    run = isolated_run(out, exe)
    trace = run("capture.xum", "--sim", "-", data=vectors_text(case).encode())
    verify_trace(case, trace.decode())
    costs = hardware(out, [exe, "capture.xum"], "capture", recorder.INPUTS, recorder.OUTPUTS,
                     case.vectors)

    text = (meter.HERE / "meter.toml").read_text()
    work = bank(exe, root / "meter", "meter", text, 24)
    probes = meter.reference(False)
    check = meter.check_software(work, False, True)
    require(meter.trace(exe, work, probes) is None, "meter mismatch")
    faults = meter.faults(exe, work, probes)
    require({k: v["sample"] for k, v in faults.items()} ==
            dict(swap=2, ignore_wait=4, clear_wrong_word=6), faults)
    return dict(capture=len(case.vectors), hardware=costs, meter=len(probes.rows),
                counters=probes.stats, software=check, first_faults=faults)


def check(exe):
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        return dict(panels=panels(exe, root), independent=independent(exe, root))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    print(json.dumps(check(parser.parse_args().compiler.resolve(strict=True)), indent=2))
