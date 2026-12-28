"""Perturb the mapped bit, its source invariant, or one live OpenSTA constraint."""
from copy import deepcopy
import json
import shutil
import subprocess

from extensions.ihp.sg13g2_v13.engine.dual import endpoints, intent, report
from extensions.ihp.sg13g2_v13.engine.timing.sg13g2 import LIBRARIES, LIBRARY_PREFIX
from ..stage57sta.reference import CORNERS, digest, require
from ..stage64sta.faults import changes, paths
from . import LAYOUTS, TOP, logical


def reject(action, expected):
    try:
        action()
    except ValueError as error:
        require(str(error).startswith(expected), (expected, error))
        return str(error)
    raise AssertionError(f"expected {expected}")


def structural(layout, folder, module, record):
    meta = json.loads((folder/"design.netmap").read_bytes())
    graph = json.loads((folder/"design.ir").read_bytes())

    def inspect(net, ir):
        clocks, chains, ports = intent.resolve(meta, ir, record["relation"])
        return endpoints.inspect(net, meta, ir, clocks, chains, ports)

    original, table = inspect(module, graph)
    require(table == record["endpoint_inventory"] and len(original["pairs"]) == 77,
            "physical control did not reproduce the delivery")
    slots = LAYOUTS[layout]
    low, high = (slots.index(name) for name in ("q0", "q1"))
    failures = {}
    for name, pin, value, code in (
            ("wrong_tie", slots.index("one"), "0", "E_PORT"),
            ("unknown", slots.index("marker"), "x", "E_PORT"),
            ("grounded_data", low, "0", "E_PORT"),
            ("undriven", high, 999999, "E_PATH"),
            ("missing_bit", high, None, "E_PORT")):
        net = deepcopy(module)
        bits = net["ports"]["queued"]["bits"]
        if value is None:
            bits.pop(pin)
        else:
            bits[pin] = value
        failures[name] = reject(lambda: inspect(net, graph), code)
    for edge in ("reset_value", "next"):
        ir = deepcopy(graph)
        top = ir["definitions"][TOP]
        top["nodes"][top["signals"]["marker"][edge]]["value"] = 1
        failures[edge] = reject(lambda: inspect(module, ir), "E_STATE")

    # Both bits remain dynamic. The timing task can still count the 77
    # physical pairs, so independently check what these two Q pins mean.
    net = deepcopy(module)
    bits = net["ports"]["queued"]["bits"]
    bits[high], bits[low] = bits[low], bits[high]
    swapped, _ = inspect(net, graph)
    require(len(swapped["pairs"]) == 77, "unexpected width after a permutation")
    failures["swapped_data"] = reject(lambda: logical(layout, swapped, net), "unexpected, repeated").split(":")[0]
    return failures


def rerun(folder, module, record, libs, work):
    """Cut one local queue path. With reviewed clocks, restore one waived crossing as well."""
    reviewed = record["relation"]["kind"] == "asynchronous"
    change, = [row for row in changes(module, reviewed) if row[0] in ("local", "swap")]
    name, old, new, affected, restored = change
    original = (folder/"design.sdc").read_text()
    require(not old or original.count(old) == 1, "ambiguous prior waiver")
    work.mkdir()
    (work/"design.sdc").write_text(original.replace(old, new) if old else original + new + "\n")
    shutil.copyfile(folder/"mapped.v", work/"mapped.v")
    results = {}
    for corner in CORNERS:
        script = corner+".tcl"
        shutil.copyfile(folder/script, work/script)
        shutil.copyfile(libs/(LIBRARY_PREFIX+corner+".lib"), work/"view.lib")
        require(digest(work/"view.lib") == LIBRARIES[corner], corner)
        for source in ("effective.sdc", "precise.sdc"):
            (work/source).unlink(missing_ok=True)
        result = subprocess.run(["sta", "-no_init", "-no_splash", "-exit", script],
                                cwd=work, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                timeout=120, check=True)
        log = result.stdout
        (work/f"{corner}.log").write_text(log)
        effective, precise = [(work/f"{key}.sdc").rename(work/f"{corner}.{key}.sdc").read_text()
                              for key in ("effective", "precise")]
        token = record["views"][corner]["token"]
        before = (folder/f"{corner}.log").read_text()
        altered = reject(lambda: report.parse(log, effective, record, corner, token, precise),
                         "E_COVERAGE")
        base, after = paths(before), paths(log)
        require(base.keys() == after.keys()
                and {k for k in base if base[k] and not after[k]} == affected
                and {k for k in base if after[k] and not base[k]} == restored
                and all(base[k] == after[k] for k in base if k not in affected | restored),
                f"unexpected {name} observations")
        results[corner] = dict(observed=sum(map(bool, after.values())), rejected=altered)
    return dict(removed=old, added=new, lost=sorted(affected), found=sorted(restored), views=results)
