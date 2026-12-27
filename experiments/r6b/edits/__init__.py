"""Contracts for a live replacement of the native MCU's CPU definition."""
from ...r5.edits import diff, fingerprint, hierarchy
from ...stage5.runner import edit
from ...stage7d.long_session import encode
from ...stage8b.system import IMAGES

OLD, NEW = "IrqCore32", "PipeCore32"
CPU = "NativeMcu.board.soc.core.cpu"
BUS = {"axi": "CoreAxi", "ahb": "CoreAhb"}


def interface(ir):
    """Compare the whole signature except for origin and module name."""
    signature = ir["signature"]
    result = {k: v for k, v in signature.items() if k not in ("module", "source")}
    for group in ("inputs", "outputs", "domains"):
        result[group] = {name: {k: v for k, v in item.items() if k != "at"}
                         for name, item in signature[group].items()}
    return result


def core_cost(ir):
    regs = [s for s in ir["signals"].values() if s["role"] == "register"]
    return dict(register_bits=sum(s["width"] for s in regs), ir_nodes=len(ir["nodes"]),
                signature_sha256=fingerprint(encode(interface(ir))))


def swap(bus, previous, files, old_graph, new_graph):
    wrapper = BUS[bus] + ".xdl"
    change = diff(previous, files)
    if (change["removed"] != [OLD+".xdl"] or change["added"] != [NEW+".xdl"]
            or change["modified"] != [wrapper]
            or edit(previous[wrapper], f"inst cpu = {OLD}(", f"inst cpu = {NEW}(") != files[wrapper]):
        raise ValueError("expected just the CPU library and its wrapper binding to change")
    if any(previous[p] != files[p] for p in IMAGES.values()):
        raise ValueError("different image at CPU switch")
    paths = dict(hierarchy(old_graph))
    if paths[CPU] != OLD or dict(hierarchy(new_graph)) != paths | {CPU: NEW}:
        raise ValueError("changed instance path or child definition")
    return change


def broken_binding(files, bus, core, fault):
    path = BUS[bus] + ".xdl"
    if fault == "missing":
        other = NEW if core == OLD else OLD
        before, after = f"inst cpu = {core}(", f"inst cpu = {other}("
    elif fault == "width":
        before, after = "req_ready = bridge.req_ready,", "req_ready = bridge.rsp_data,"
    else:
        raise ValueError(f"unknown binding fault {fault}")
    return files | {path: edit(files[path], before, after)}


def check_span(files, position, filename, word):
    line = files[filename].splitlines()[position["line"]-1]
    if (position["file"] != filename or position["line"] < 1
            or line[position["column"]-1:position["end_column"]-1] != word):
        raise ValueError(f"expected {word} in {filename}, got {position}")


def binding_error(reply, files, bus, core, fault):
    diag = reply["diagnostic"]
    expected = {"missing": "E_MODULE", "width": "E_TYPE"}[fault]
    if (reply["ok"] is not False or "artifacts" in reply or "trace" in reply
            or diag["instance"] != CPU or diag["code"] != expected or diag["event"] is not None):
        raise ValueError(f"{bus}/{core}: expected {expected} on {CPU}")
    wrapper = BUS[bus] + ".xdl"
    if fault == "missing":
        absent = NEW if core == OLD else OLD
        check_span(files, diag["primary"], wrapper, absent)
        if absent+".xdl" in files or diag["secondary"] is not None:
            raise ValueError("missing definition still in the project")
    else:
        check_span(files, diag["primary"], wrapper, "rsp_data")
        check_span(files, diag["secondary"], core+".xdl", "req_ready")
    return {key: diag[key] for key in ("code", "instance", "primary", "secondary")}
