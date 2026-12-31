"""Change image contents with all sources, parameters and image paths held fixed."""
from contextlib import contextmanager
import json
from shutil import copyfile

from xumi_tools.project import build, ProjectError
from .fixtures import IMAGE, IMAGES, require
from .projects import UNITS, check_lock, check_traces, states


@contextmanager
def replace(path, content):
    original = path.read_bytes()
    try:
        if content is None:
            path.unlink()
        else:
            path.write_bytes(content)
        yield
    finally:
        path.write_bytes(original)


def switch(work, compiler, first, *, reuse_unused=False):
    path, lock = work / "switch.toml", work / "switch.lock"
    scan = work / "scan.jsonl"
    copyfile(work / "scan-original.jsonl", scan)
    faults = {}
    cache = work.parent / "cache" / ("extra" if reuse_unused else "switch")

    def run(repin=False):
        return build(path, compiler, locked=not repin, write_lock=repin,
                     events=True, cache=cache, reuse_unused=reuse_unused)

    def reject(label, code, *, repin=False):
        previous = lock.read_bytes()
        try:
            run(repin)
        except ProjectError as error:
            require(error.code == code, f"{label}: {error.code} {error}")
            require(lock.read_bytes() == previous, f"{label}: lock changed on failure")
            faults[label] = dict(code=code)
            return error.context
        raise ValueError(f"unexpected acceptance: {label}")

    def mismatch(label, signal, index, expected, actual):
        context = reject(label, "E_MISMATCH", repin=True)
        require((context["unit"], context["test"]) == ("@root", "scan"), context)
        event = context["diagnostic"]["event"]
        require((event["index"], event["phase"], event["signal"], event["inputs"]["scan_addr"],
                 event["expected"], event["actual"]) ==
                (index, "after", signal, index - 1, expected, actual), event)
        faults[label].update(event=index, signal=signal, expected=expected, actual=actual)

    def accept(program, changed):
        result = run(repin=True)
        units = result.report["units"]
        traces = check_traces(units, {"scan": 256})
        return dict(lock=check_lock(path, compiler, program + "/off"),
                    state=states(units, changed), trace=traces["scan"]["sha256"],
                    outputs={k: v["sha256"] for k, v in units.items()})

    initial = accept("original", UNITS)
    states(run().report["units"], set())
    damaged = json.loads(lock.read_bytes())
    damaged["packages"]["machine"]["images"]["DATA"]["sha256"] = "0" * 64
    with replace(lock, (json.dumps(damaged, sort_keys=True, indent=2) + "\n").encode()):
        reject("tampered_lock", "E_LOCK")
    for key, name in IMAGES.items():
        source = work / name
        with replace(source, None):
            reject("missing_" + key, "E_INPUT")
        with replace(source, b"not-a-word\n"):
            diff = reject("stale_" + key, "E_LOCK")["changed"]
            require(diff == ["packages", "machine", "images", key, "sha256"], diff)
            label = "bad_" + key
            error = reject(label, "E_IMAGE", repin=True)
            diag = error["diagnostic"]
            primary = diag["primary"]
            require(error["unit"] == "machine" and primary["file"] == name and
                    primary["line"] == primary["column"] == 1, error)
            instance = {"CODE": "DmaSoc.boot", "DATA": "DmaSoc.shared"}[key]
            require(diag["instance"] == instance, diag)
            faults[label].update(file=name, instance=instance)
    ram = work / "data.hex"
    words = ram.read_bytes().splitlines(keepends=True)
    old = int(words[0], 16)
    words[0] = f"{old ^ 1:08x}\n".encode()
    with replace(ram, b"".join(words)):
        mismatch("valid_wrong_ram", "probe_ram", 1, old, old ^ 1)
    machine = work / "machine-off.toml"
    text = machine.read_bytes()
    # A root-level binding could satisfy a flat top-level run, but cannot
    # substitute for the dependency's own requirements when built separately.
    binding = b'CODE = "code.hex"\n'
    with replace(machine, text.replace(binding, b"")), replace(
            path, path.read_bytes() + b"\n[images]\n" + binding):
        wanted = reject("caller_only", "E_IMAGE", repin=True)
        require(wanted["unit"] == "machine" and
                wanted["diagnostic"]["instance"] == "DmaSoc.boot", wanted)
    rom = int((work / "code.hex").read_bytes().splitlines()[0], 16)
    swapped = text.replace(b'CODE = "code.hex"', b'CODE = "data.hex"')
    swapped = swapped.replace(b'DATA = "data.hex"', b'DATA = "code.hex"')
    with replace(machine, swapped):
        reject("swapped_lock", "E_LOCK")
        mismatch("swapped", "probe_ram", 1, old, rom)
    copyfile(work / "code.hex", work / "identical.hex")
    with replace(machine, text.replace(b"code.hex", b"identical.hex")):
        diff = reject("moved_image", "E_LOCK")["changed"]
        require(diff == ["packages", "machine", "images", "CODE", "path"], diff)
        remapped = run(repin=True).report["units"]
        states(remapped, {"machine", "@root"})
        require(check_traces(remapped, {"scan": 256})["scan"]["sha256"] == initial["trace"],
                "remapping an identical ROM changed observed pins")
        locked = json.loads(lock.read_bytes())["packages"]["machine"]["images"]["CODE"]
        require(locked["path"] == "identical.hex", locked)
    states(run(repin=True).report["units"], set())
    with replace(work / "code.hex", IMAGE.read_bytes()):
        reject("firmware_changed", "E_LOCK")
        mismatch("valid_wrong_rom", "probe_rom", first["event"], first["expected"], first["actual"])
        with replace(scan, (work / "scan-dirty.jsonl").read_bytes()):
            selected = accept("dirty", {"machine", "@root"})
            states(run().report["units"], set())
    reject("reverted_without_lock", "E_LOCK")
    restored = accept("original", set())
    require(restored == initial | dict(state=restored["state"]), "restore did not reproduce first build")
    require(initial["lock"] != selected["lock"] and initial["trace"] != selected["trace"], selected)
    for key in UNITS:
        same = initial["outputs"][key] == selected["outputs"][key]
        require(same == (key == "pipeline"), f"{key}: wrong image dependency")
    return dict(faults=faults, initial=initial, selected=selected, restored=restored["state"])
