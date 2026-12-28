"""Perturb one declaration, implementation, or package selection at a time."""
from shutil import copytree

from . import EXAMPLE, ICE, LOCAL, require
from .trials import bind, edit


MANIFEST = "package.toml"
MUTATIONS = {
    "unknown_field": (MANIFEST, "latency = 1", "latency = 1\nunknown = 0", "E_BIND"),
    "reset_priority": (MANIFEST, 'priority = "reset"', 'priority = "enable"', "E_BIND"),
    "bad_pin": (MANIFEST, 'D = "data"', 'D = "enable"', "E_PIN"),
    "polarity": (MANIFEST, 'polarity = "high"', 'polarity = "low"', "E_CONTRACT"),
    "reset_value": (MANIFEST, "reset_value = 0", "reset_value = 1", "E_CONTRACT"),
    "wrong_edge": (MANIFEST, 'edge = "rising"', 'edge = "falling"', "E_CONTRACT"),
    "clock_role": (MANIFEST, 'clock = "clk", data = "data"', 'clock = "data", data = "clk"', "E_CONTRACT"),
    "state_bits": (MANIFEST, "state_bits = 1", "state_bits = 2", "E_CONTRACT"),
    "latency": (MANIFEST, "latency = 1", "latency = 2", "E_CONTRACT"),
    "dependencies": (MANIFEST, 'y = ["flags"]', 'y = []', "E_CONTRACT"),
    "width": (MANIFEST, 'flags = 2', 'flags = 1', "E_PIN"),
    "parameters": (MANIFEST, "W = 2", "W = 3", "E_SELECT"),
    "bit_order": (MANIFEST, '["flags[0]", "flags[1]"]', '["flags[1]", "flags[0]"]', "E_SIM"),
    "inverted_enable": ("SampleReg.xdl", "enable ? data : stored", "enable ? stored : data", "E_CONTRACT"),
    "bad_source": ("SampleReg.xdl", "drive q = stored", "drive q = missing", "E_COMPILE"),
    "second_state": ("SampleReg.xdl", "next stored = enable ? data : stored\n        drive q = stored",
                     "reg late: bit = 0\n        next stored = enable ? data : stored\n"
                     "        next late = stored\n        drive q = late", "E_CONTRACT"),
    "model_pin": ("LabGate.v", "[1:0] F", "[2:0] F", "E_PIN"),
    "extra_cycle": ("LabReg.v", "    always", "    reg stage;\n    always @(posedge CK)\n"
                    "        if (CLR) stage <= 0; else if (EN) stage <= D;\n    always", "E_SIM"),
}


def faults(work, compiler, model):
    work.mkdir()
    source = EXAMPLE/"Bank.xdl"
    results = {}

    def reject(name, error, packages, device="lab", **kwargs):
        message = bind(compiler, source, work/"rejected", device, packages, error=error, **kwargs)
        if name in ("unknown_field", "reset_priority", "bad_pin", "width"):
            context = ("package.toml", "bindings.gate" if name == "width" else "bindings.reg")
        elif name in ("parameters", "bit_order", "model_pin", "dependencies") or device == "ice40":
            context = ("Gate.xdl", "Bank.choose", "ice40.register.gate" if device == "ice40" else "local.cells.gate")
        elif name == "wrong_device":
            context = ("ice40.register.reg",)
        elif name == "unknown_binding":
            context = ("local.cells.missing",)
        elif name == "bad_source":
            context = ("SampleReg.xdl", "Bank.left.stage", "E_NAME")
        else:
            context = ("SampleReg.xdl", "Bank.left.stage", "Bank.right.stage", "local.cells.reg")
        require(all(item in message for item in context), f"{name}: incomplete diagnostic {message}")
        results[name] = error

    for name, (filename, old, new, code) in MUTATIONS.items():
        local = copytree(LOCAL, work/name)
        edit(local/filename, old, new)
        if name == "extra_cycle":
            edit(local/filename, "Q <= D;", "Q <= stage;")
        reject(name, code, [local])

    reject("wrong_device", "E_SELECT", [LOCAL, ICE], select=["ice40.register.reg"])
    reject("unknown_binding", "E_SELECT", [LOCAL], select=["local.cells.missing"])
    ambiguous = copytree(LOCAL, work/"two choices")
    manifest = ambiguous/MANIFEST
    old = manifest.read_text()
    reg = old[old.index("[bindings.reg]"):old.index("[bindings.gate]")]
    manifest.write_text(old + "\n" + reg.replace("[bindings.reg]", "[bindings.alternate]"))
    reject("ambiguous", "E_SELECT", [ambiguous])
    resolved = bind(compiler, source, work/"resolved", "lab", [ambiguous],
                    select=["local.cells.alternate", "local.cells.gate"])
    for side in ("left", "right"):
        chosen = resolved["instances"][f"Bank.{side}.stage"]["binding"]
        require(chosen == "local.cells.alternate", f"wrong recovered binding for {side}")
    if model:
        reject("missing_model", "E_MODEL", [LOCAL, ICE], "ice40")
        reject("wrong_digest", "E_MODEL", [LOCAL, ICE], "ice40", model=LOCAL/"LabReg.v")
    restored = bind(compiler, source, work/"rejected", "lab", [LOCAL])
    require(len(restored["instances"]) == 3, "failed to recover original selection")
    return results
