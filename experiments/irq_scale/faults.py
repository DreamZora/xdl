"""Real RTL source swaps invisible to a symmetric all-enabled test."""
from pathlib import Path
from tempfile import TemporaryDirectory

from ..mcu.faults import Fault, _check
from ..stage5.runner import edit
from . import generate


def mutations(work, ports, binaries, rows):
    cases = {
        "lost_pulse": ("IrqCell", Fault("pulse | (latched & !take)", "(pulse | latched) & !take",
                                       5, "pending", 1, 0)),
        "swap_lanes": ("IrqBank", Fault("pulse = bit_at(events, 27)", "pulse = bit_at(events, 28)",
                                       10, "pending", 0xaaaaaaaa, 0xb2aaaaaa)),
        "swap_banks": ("IrqTree", Fault("events = events27,", "events = events28,",
                                        202, "pending", 0xffffffff, 0, "before")),
    }
    result = {}
    for name, (module, fault) in cases.items():
        with TemporaryDirectory(dir=work) as temp:
            folder = Path(temp)
            generate.materialize(folder)
            path = folder / (module + ".xdl")
            source = path.read_text()
            if name.startswith("swap"):
                text = edit(source, fault.old, "TEMP")
                text = edit(text, fault.new, fault.old)
                text = edit(text, "TEMP", fault.new)
            else:
                text = edit(source, fault.old, fault.new)
            path.write_text(text)
            _check(folder, ports, binaries, rows, fault)
            result[name] = dict(module=module, sample=fault.sample, phase=fault.phase,
                                signal=fault.pin, expected=fault.expected, actual=fault.actual)
    return result
