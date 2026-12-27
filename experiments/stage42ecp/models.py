"""Keep simulation eligibility distinct from accepting an undriven shell in Icarus."""
from collections import Counter
from pathlib import Path
import re
import subprocess

from ..stage7d.measure import digest
from ..stage37 import MODELS, verified
from ..stage39b.shared import check, require, word
from ..stage39ecp.flow import simulate


def libraries(base, old, new):
    result = {}
    for version, root, directory, name in [
        ("v0.52", old, "ecp5", "cells_sim.v"),
        ("v0.72", new, "lattice", "cells_sim_ecp5.v"),
    ]:
        dest = base/version
        dest.mkdir()
        for key, expected in MODELS[version]["sha256"].items():
            path = Path(key)
            if path.parent.name == directory:
                content = (root/directory/path.name).read_bytes()
                (dest/path.name).write_bytes(verified(content, expected, key))
        result[version] = dest/name
        require("(* blackbox *)\nmodule DP16KD(" in (dest/name).read_text(),
                f"{version}: recheck new library")
    return result


def guard(work, model, name):
    script = (f'read_verilog -I{model.parent} "{model}" {name}.v; '
              "hierarchy -simcheck -top Ram")
    process = subprocess.run(["yosys", "-qp", script], cwd=work, text=True,
                             capture_output=True, timeout=90)
    (work/f"{name}-{model.parent.name}.log").write_text(process.stderr)
    if name == "native":
        errors = [s for s in process.stderr.splitlines() if s.startswith("ERROR:")]
        require(process.returncode == 1 and len(errors) == 1 and
                re.fullmatch(r"ERROR: Module .\\DP16KD' referenced in module .\\Ram' "
                             r"in cell .\\cells\.0\.[0-3]' is a blackbox/whitebox module\.", errors[0]),
                f"unexpected simulation eligibility result: {errors}")
        return "blackbox"
    process.check_returncode()
    return "no_blackbox"


def raw(work, models, mapped, depth, variant):
    counts = Counter(c["type"] for c in mapped["cells"].values())
    outputs = {}
    for version, model in models.items():
        trace = simulate(work, "native", model, counts)
        # Preserve the real failure. Another first difference must not be silently ignored.
        lines = trace.splitlines()
        # With a separate hold register, the IL output can hide the undriven
        # primitive for the reset cycle. The SV variants expose it immediately.
        first = 2 if variant == "forward_il" else 1
        group = "initial" if first == 2 else "boot"
        index = 2*(first-1)
        try:
            check(trace, depth)
        except ValueError as error:
            require(str(error).startswith(f"{group}: expected {first} S "), str(error))
        else:
            raise ValueError("unexpected simulation success from black box")
        cycle = 6*depth+4
        require(lines[-1] == f"END {cycle}" and len(lines) == 2*cycle
                and lines[index] == f"{first} S xxxxxxxxxxxxxxxx 0000000000000000", "wrong first failure")
        path = work/f"{version}.trace"
        (work/"native.trace").rename(path)
        outputs[version] = dict(status="not_verified", first=lines[index], expected=word(0) if first == 2 else 0,
                                sha256=digest(path), native=guard(work, model, "native"),
                                distributed=guard(work, model, "distributed"))
    require(outputs["v0.52"] == outputs["v0.72"], "library effect changed")
    return outputs
