"""A stopped clock, a falling edge and a wrong-edge physical model."""
import json
import shutil

from ..stage54bind import require, run
from ..stage54bind.boundaries import falling
from ..stage54bind.trials import digest, edit
from .hardware import parse
from . import HERE


def events(rising=False):
    rows = []
    state = None
    for old in range(4):
        for rst in range(2):
            for data in range(4):
                # Preload each old value, then vary reset/data while stopped.
                for r, value in ((1, old), (rst, data)):
                    for phase, clk in enumerate((0, 1, 0)):
                        if phase == (1 if rising else 2):
                            state = value if r else 3
                        rows.append(dict(inputs=dict(clk=clk, rst=r, data=value), expect=dict(q=state)))
    return rows


def simulate(work, rtl, *models):
    run("iverilog", "-g2012", "-s", "Probe", "-o", "probe", rtl, *models, HERE / "probe.sv", cwd=work)
    raw = run("vvp", "probe", cwd=work).splitlines()
    require(len(raw) == 192, raw[:4])
    return [None if value == "xx" else int(value, 2) for value in raw]


def exercise(work, compiler, native):
    work.mkdir()
    # The 54c control ends with the bad external model after checking its rejection.
    falling(compiler, work)
    local = work / "pair"
    reference = json.loads((work / "falling/binding.json").read_bytes())
    lock = work / "original.lock"
    lock.write_text(json.dumps(reference["lock"], sort_keys=True, indent=2) + "\n")
    model = local / "LabReg.v"
    command = [compiler, work / "Top.xdl", "--extension", local, "--device", "lab"]
    run(*command, "--extension-lock", lock, "--emit", "v", error="E_LOCK")

    rows = events()
    stimulus = "".join(json.dumps(r) + "\n" for r in rows)
    expected = [r["expect"]["q"] for r in rows]
    encoded = "".join(f"{v['clk']}{v['rst']}{v['data']:02b}\n" for v in (r["inputs"] for r in rows))
    result = {}
    for name, correct in (("wrong_edge", False), ("falling", True)):
        if correct:
            edit(model, "posedge", "negedge")
            command.extend(["--extension-lock", lock])
        report = json.loads(native(command, "--emit", "binding"))
        clock = report["instances"]["Top.stage"]["clock"]
        require(clock["root_port"] == "clk" and clock["status"] == "unconstrained", clock)
        actual = [json.loads(line) for line in native(command, "--events", "-", inputs=stimulus).splitlines()]
        summary = actual.pop()
        require(summary["checked"] == len(rows) and summary["status"] == "ok", summary)
        require(actual == [dict(event=i, after=r["expect"]) for i, r in enumerate(rows, 1)], name)
        physical = [r["expect"]["q"] for r in events(rising=not correct)]
        misses = [i for i, pair in enumerate(zip(expected, physical, strict=True), 1) if pair[0] != pair[1]]
        require(bool(misses) != correct, misses)
        for fmt in ("v", "sv"):
            cwd = work / (name + "-" + fmt)
            cwd.mkdir()
            shutil.copyfile(model, cwd / "LabReg.v")
            (cwd / "levels.bin").write_text(encoded)
            rtl = cwd / ("bound." + fmt)
            rtl.write_text(native(command, "--emit", fmt))
            parse(cwd, rtl, "Top")
            dialect = "-sv " if fmt == "sv" else ""
            run("yosys", "-q", "-p", f"read_verilog {dialect}{rtl.name}; read_verilog LabReg.v; "
                "synth -top Top; check -assert; write_verilog -noattr mapped.v", cwd=cwd)
            require(simulate(cwd, rtl, model) == physical, f"{name} {fmt} physical leaf")
            require(simulate(cwd, "mapped.v") == physical, f"{name} {fmt} mapped leaf")
        result[name] = dict(model=digest(model), logical=summary, mismatches=len(misses),
                            first=misses[:1])
    return result
