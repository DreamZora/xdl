"""Exercise two copyable, offline users of the same explicit APB and cell packages."""
import argparse
import json
import os
from pathlib import Path
from shutil import copy2, copytree
import subprocess
from tempfile import TemporaryDirectory

from experiments.stage55install.__main__ import runtimes
from xumi_tools.coverage import require
from .apps.calibrator import oracle as calibration
from .apps.ledger import oracle as billing
from .physical import physical

HERE = Path(__file__).resolve().parent
PROTOCOL = HERE.parent / "stage97/protocols/apb/lib"
REPORT = HERE.parents[1] / "docs/measurements/stage-99/offline.json"
OUTPUTS = ("v", "sv", "rtlil", "gates", "netmap", "panel.v", "panel.sv", "panel.binding")
APPS = {"calibrator": ("sensor.scaling", calibration), "ledger": ("meter.tariff", billing)}


def install(top, root):
    app = HERE / "apps" / top
    root.mkdir()
    for name in (top + ".xum", "short.jsonl"):
        copy2(app / name, root)
    if top == "calibrator":
        copy2(app / "levels.hex", root)
    copy2(HERE / "Makefile", root)
    copytree(app / "lib", root / "lib")
    copytree(PROTOCOL, root / "protocol")
    copytree(HERE / "cells", root / "cells")
    # Decoys have matching logical paths but are outside every declared root.
    for name in ("io/apb.xum", "panel/cells/flags.xum", "package.toml"):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("unselected\n")


def isolated(root, compiler, paths):
    # Keep the working directory at the same absolute location for source maps.
    command = ["bwrap", "--unshare-all", "--die-with-parent", "--clearenv",
               "--ro-bind", compiler, "/xumi", "--dir", root]
    for path in paths:
        command += ["--ro-bind", path, path]
    for path in root.iterdir():
        if path.name not in {"Makefile", "out"}:
            command += ["--ro-bind", path, path]
    return [*command, "--chdir", root, "/xumi"]


def check_trace(output, vectors):
    replies = list(map(json.loads, output.splitlines()))
    total = len(vectors)
    require(replies.pop() == dict(checked=total, samples=total, engine="interpreter",
                                  status="ok"), "wrong trace summary")
    for i, (reply, vector) in enumerate(zip(replies, vectors, strict=True), 1):
        require(reply == dict(sample=i, after=vector["expect"], before=vector.get("before")),
                (i, reply, vector))


def failures(root, run, compiler, top, key, make):
    """Inject one fault at a time and restore the same inputs and lock."""
    source = [top + ".xum", "--library-root", "lib/1", "--library-root", "protocol"]
    flags = [*source, "--extension", "cells/1"]
    image = ["--image", "LEVELS=levels.hex"] if top == "calibrator" else []
    records = {}

    def reject(case, error, *args):
        response = run(*args, error=error)
        records[case] = response.splitlines()[0].replace(str(root), ".")

    reject("missing_protocol", "E_IMPORT: unbound library io.apb",
           compiler, *source[:3], "--extension", "cells/1", *image)
    reject("missing_cells", "E_IMPORT: unbound library panel.cells.flags",
           compiler, *source, *image)
    reject("ambiguous_root", f"E_LIBRARY: ambiguous library {key}",
           compiler, *flags, *image, "--library-root", "lib/2")
    reject("conflicting_cells", "E_EXTENSION: conflicting extension panel.cells",
           compiler, *flags, *image, "--extension", "cells/2")
    reject("stale_source", "sources.json differ", *make, "LIB=2", "verify")
    reject("stale_extension", "E_LOCK:", compiler, *source, "--extension", "cells/2",
           "--extension-lock", "lock/cells.lock", *image)
    reject("overwrite_lock", "Choose a fresh LOCK", *make, "record")
    model = root / "cells/1/alarm_v1.v"
    first = model.read_text()
    model.write_text(first.replace("A & B", "A | B"))
    reject("model_only", "E_LOCK:", *make, "verify")
    model.write_text(first)
    (root / "extra").mkdir()
    blocked = "extra/" + key.split(".")[0]
    reject("shadow_directory", "would block library candidate", compiler, *flags, *image,
           "--library-root", "extra", "--emit", "v", "-o", blocked)
    require(not (root / blocked).exists(), blocked)
    if image:
        path = root / "levels.hex"
        first = path.read_text()
        path.write_text("02\n" + first[3:])
        reject("stale_rom", "levels.hex differ", *make, "verify")
        path.write_text(first)
        reject("missing_rom", "E_IMAGE: missing memory image LEVELS", compiler, *flags)
        path = root / source[0]
        first = path.read_text()
        path.write_text(first.replace("scaling.convert", "scaling.adjust"))
        reject("private_call", "E_VISIBILITY: scaling does not export adjust",
               compiler, *flags, *image)
        path.write_text(first)
    return records


def consumer(base, top, compiler, paths):
    key, oracle = APPS[top]
    staged = base / "prepared"
    root = base / "outside project"
    install(top, staged)
    make = ["make", "-s", f"XUMI={compiler}", f"TOP={top}"]

    def run(*args, error=None, cwd=root):
        proc = subprocess.run(args, cwd=cwd, env=dict(os.environ, LC_ALL="C"),
                              text=True, capture_output=True, timeout=30)
        if error:
            message = proc.stdout + proc.stderr
            require(proc.returncode != 0 and error in message, (args, error, message))
            return message
        require(proc.returncode == 0, (args, proc.returncode, proc.stderr, proc.stdout[:600]))
        return proc.stdout

    run(*make, "record", cwd=staged)
    run(*make, "sim", cwd=staged)
    # Ship inputs and locks to a new location. Do not bring the compiled artifacts.
    staged.rename(root)
    (root / "out").rename(base / "first outputs")
    first_lock = {p.name: p.read_bytes() for p in (root / "lock").iterdir()}
    versions = {}
    top_inputs = None
    original = None
    rejected = None
    for lib, cell in ((1, 1), (2, 1), (1, 2), (2, 2), (1, 1)):
        tag = f"{lib}+{cell}"
        lock = "lock" if tag == "1+1" else "lock-" + tag
        args = [*make, f"LIB={lib}", f"CELL={cell}", f"LOCK={lock}"]
        if lock != "lock":
            run(*args, "record")
        vectors = oracle.vectors(lib, cell)
        trial = [row["inputs"] for row in vectors]
        if top_inputs is not None:
            require(trial == top_inputs, "input sequence changed with dependency")
        else:
            top_inputs = trial
        (root / "test.jsonl").write_text("".join(json.dumps(v) + "\n" for v in vectors))
        verified = json.loads(run(*args, "all"))
        require(verified["ok"] and set(verified["verified"]) == {"map", *OUTPUTS[:4]}, verified)
        trace = run(*args, "VECTORS=test.jsonl", "sim")
        check_trace(trace, vectors)
        graph = json.loads((root / lock / "sources.json").read_text())
        selected = {item["key"]: item["path"] for item in graph["bindings"]}
        require(selected == {key: f"lib/{lib}/" + key.replace(".", "/") + ".xum",
                             "io.apb": "protocol/io/apb.xum",
                             "panel.cells.flags": f"cells/{cell}/flags.xum"}, selected)
        artifacts = {k: (root / "out" / k).read_text() for k in OUTPUTS}
        package = json.loads((root / lock / "cells.lock").read_text())
        require(package == json.loads(artifacts["panel.binding"])["lock"], "wrong cell lock")
        require(package["packages"]["panel.cells"]["version"] == f"{cell}.0.0", package)
        if tag in versions:
            require((trace, artifacts) == original, "rollback did not restore artifacts")
            require(first_lock == {p.name: p.read_bytes() for p in (root / lock).iterdir()},
                    "original lock changed")
            break

        command = [*isolated(root, compiler, paths), top + ".xum", "--library-root", f"lib/{lib}",
                   "--library-root", "protocol", "--extension", f"cells/{cell}",
                   "--extension-lock", f"{lock}/cells.lock"]
        if top == "calibrator":
            command += ["--image", "LEVELS=levels.hex"]
        for name, expected in artifacts.items():
            device = ["--device", "panel"] if name.startswith("panel.") else []
            actual = run(*command, *device, "--emit", name.removeprefix("panel."))
            require(actual == expected, (top, tag, name, "isolated output mismatch"))
        require(run(*command, "--sim", "test.jsonl") == trace, "isolated trace mismatch")
        hardware = physical(root, run, top, cell, vectors)
        versions[tag] = dict(bindings=selected, samples=len(vectors), hardware=hardware,
                             sample_7=vectors[6]["expect"], sample_26=vectors[25]["expect"])
        if original is None:
            require([json.loads(line) for line in (root / "short.jsonl").read_text().splitlines()] ==
                    vectors[:7 if top == "calibrator" else len(vectors)], "short example drift")
            original = trace, artifacts
            rejected = failures(root, run, compiler, top, key, make)
    return dict(versions=versions, rejections=rejected, restored=list(OUTPUTS) + ["sim", "lock"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", required=True, type=Path)
    parser.add_argument("--check", action="store_true")
    options = parser.parse_args()
    binary = options.compiler.resolve(strict=True)
    headers = subprocess.check_output(["readelf", "-lW", binary], text=True)
    shared = runtimes(binary) if "INTERP" in headers else []
    results = {}
    for design in APPS:
        with TemporaryDirectory(dir="/tmp") as tmp:
            results[design] = consumer(Path(tmp), design, binary, shared)
    if options.check:
        # The historical lock and diagnostics use the original source suffix.
        # Reject any stale filename in the current output before comparison.
        observed = json.dumps(results)
        require(".xdl" not in observed, "legacy source in current output")
        archived_names = json.loads(observed.replace(".xum", ".xdl"))
        require(archived_names == json.loads(REPORT.read_text()), "off-tree evidence changed")
    else:
        print(json.dumps(results, ensure_ascii=False, sort_keys=True, indent=2))
