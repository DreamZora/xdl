"""Relate two hidden MCU faults to emitted fields in the actual four files."""
from hashlib import sha256
import json

from ..mcu.replay import command, files
from ..rtl_map.audit import require, token
from ..stage7a.runner import invoke, success
from .system_netlist import RTL, TARGETS
from .tracking import _locations


def driver_slice(unit, signal, target, driver, text):
    """Compare declared driver spans with the named destination and each D/Q bit."""
    location = driver[target]
    start = location["line"]
    end = location.get("end_line", start)
    lines = text.splitlines()
    require(1 <= start <= end <= len(lines), f"{target}: invalid span for {signal}")
    segment = lines[start-1:end]
    if target in RTL:
        require(len(segment) == 1 and signal in segment[0], f"{target}: unrelated driver")
        expr = token(lines, location)
        require(("bus_error" if signal == "pending_value" else "spi$spi_irq") in expr,
                f"{target}: missing expression")
    else:
        wires = unit["netlists"][target]["wires"]
        origin, = [key for key, obj in wires.items() if obj["source"] == driver["source"]
                   and obj["msb"] == 31]
        if signal == "bind_controller_sources":
            require(len(segment) == 1 and segment[0].split() == ["connect", r"\bind_controller_sources", origin],
                    f"{target}: wrong interrupt source wire")
        else:
            indices = [f" [{i}]" for i in range(32)] if target == "gates" else [""]
            for pin, wire in (("D", origin), ("Q", r"\pending_value")):
                prefix = "connect \\" + pin + " "
                actual = [line.strip()[len(prefix):] for line in segment if line.strip().startswith(prefix)]
                require(actual == [wire+i for i in indices], f"{target}: wrong {signal} {pin} bits")
    return location


def mapped(work, compiler, case, label, *, change=None):
    """The byte digests refer to the originals consumed by Yosys, before optimization."""
    result = success(invoke(case.folder, [compiler, *command(case.folder, "Mcu")],
                            "--emit", "netmap", timeout=120))
    mapping = json.loads(result)
    require(mapping["top"] == "Mcu" and mapping["sources"] == files(case.folder), "netmap inputs")
    report = dict(sha256=sha256(result.encode()).hexdigest(), locations={})
    if change:
        path = change.get("instance", "Mcu")
        unit = mapping["definitions"][mapping["paths"][path]]
        signal = change.get("signal", "bind_controller_sources")
        action = "bind" if signal == "bind_controller_sources" else "next"
        driver = unit["signals"][signal]["drivers"][action]
        require(unit["source"] == change["source"] and driver["source"]["line"] == change["line"],
                f"{label}: lost source of {path}.{signal}")
        report["drivers"] = {"source": driver["source"]}
    for target in TARGETS:
        path = work / f"{label}-{target}" / ("input." + (target if target in RTL else "il"))
        text = path.read_text()
        expected = dict(sha256=sha256(text.encode()).hexdigest(), lines=len(text.splitlines()))
        require(mapping["outputs"][target] == expected, f"{label} {target}: output digest")
        if target not in RTL:
            report["locations"][target] = _locations(case.folder, mapping, text, target, False)
        if change:
            report["drivers"][target] = driver_slice(unit, signal, target, driver, text)
    return report
