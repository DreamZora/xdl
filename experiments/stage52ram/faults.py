"""Exercise the decoded pin socket after three independent, local changes."""
import re
from shutil import copyfile

from ..stage33b.__main__ import digest, run
from ..stage33b.audit import declarations
from ..stage36a.oracle import FAULT_ADDRESS, FAULT_BIT, require, word
from ..stage39b.flow import simulate
from ..stage42ecp.boundary import DATA


def predictions(depth):
    return dict(wdata=(5, DATA, DATA ^ 3),
                mask=(depth+75, word(0) ^ 1, word(0) ^ 2),
                init=(75+FAULT_ADDRESS, word(FAULT_ADDRESS), word(FAULT_ADDRESS) ^ (1 << FAULT_BIT)))


def changed_init(work, fault, layout):
    first = layout["fault"]
    x, y = re.findall(r"\d+", first["site"])
    field, offset = re.match(r"INIT_(.)\[(\d+)\]", first["error"]).groups()
    asc = (work/"decoded.asc").read_text().splitlines(keepends=True)
    line = asc.index(f".ram_data {x} {y}\n")+1+int(field, 16)
    asc[line] = f"{int(asc[line],16) ^ (1 << int(offset)):064x}\n"
    (fault/"bad.asc").write_text("".join(asc))
    run(fault, "icepack", "bad.asc", "bad.bin")
    require(digest(fault/"bad.bin") != digest(work/"ram.bin"), "unchanged packed image")
    run(fault, "iceunpack", "bad.bin", "unpacked.asc")
    require((fault/"bad.asc").read_bytes() == (fault/"unpacked.asc").read_bytes(), "roundtrip")
    chip = run(fault, "icebox_vlog", "-D", "-d", "tq144", "-l", "-n", "Chip", "unpacked.asc")
    (fault/"chip.v").write_text(declarations(chip))


def observe(work, sub, depth, layout, model):
    source = (sub/"socket.sv").read_text()
    stimuli = (sub/"stimulus.txt").read_text().splitlines(keepends=True)
    expected = (sub/"chip.log").read_text().splitlines()
    result = {}
    for name, (step, good, bad) in predictions(depth).items():
        fault = sub/name
        fault.mkdir()
        socket = source
        if name == "init":
            changed_init(work, fault, layout)
        else:
            copyfile(sub/"chip.v", fault/"chip.v")
            for i in range(2):
                require(source.count(f"({name}[{i}])") == 1, "socket pin count")
            socket = re.sub(rf"\({name}\[([01])\]\)", lambda m: f"({name}[{1-int(m[1])}])", source)
        (fault/"socket.sv").write_text(socket)
        (fault/"stimulus.txt").write_text("".join(stimuli[:step+1]))
        raw = simulate(fault, "chip", model, {"SB_RAM40_4K": depth//256}).splitlines()
        index = 2*(step-1)
        require(raw[:index] == expected[:index] and raw[index:index+2] == [
            f"{n} {phase} {bad:016b} {expected[index].split()[-1]}"
            for n, phase in ((step, "S"), (step+1, "P"))], f"{name} unexpected first error")
        require(raw[index+2].split()[3] == f"{bad:016b}" and raw[index+3:] == [f"END {step+1}"]
                and expected[index].split()[2] == f"{good:016b}", "bad downstream capture")
        result[name] = dict(step=step, expected=good, observed=bad, delayed=step+1)
    result["bitstream"] = digest(sub/"init"/"bad.bin")
    return result
