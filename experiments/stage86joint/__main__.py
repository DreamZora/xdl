"""Compare two combinations with the frozen independent project and edit records."""
import argparse
import gzip
import json
from pathlib import Path
import shutil
import signal
from tempfile import TemporaryDirectory

from xumi_tools.coverage import require
from xumi_tools.project import digest, encoded
from ..stage74edits.measure import timeout
from ..stage86accept import __main__ as serial
from ..stage86edits import Design, SYSTEMS, RC2, sha
from ..stage86edits.measure import compare
from ..stage86phases.build import binary
from ..stage87cold import edges
from ..stage88stream.__main__ import source
from . import HERE, identity as keys

VERSIONS = {"first": "joint.json", "bounded": "bounded.json"}


def reference():
    frozen = json.loads(gzip.decompress((HERE.parent / "stage86phases/first/samples.json.gz").read_bytes()))
    systems = {name: frozen["systems"][name]["outputs"]["rc2"] for name in SYSTEMS}
    accept = json.loads((serial.HERE / "results.json").read_bytes())
    require(accept["compiler"] == frozen["compilers"]["rc2"] == RC2, "wrong prior compiler")
    require(accept["first"] == serial.FIRST and accept["seal"] == serial.SEAL, "wrong task")
    original = json.loads(gzip.decompress(edges.OUTPUT.read_bytes()))
    edges.validate(original)
    return dict(systems=systems, serial={k: accept[k] for k in ("sequence", "lsp", "hardware")},
                cross={k: original[k] for k in ("suites", "replies", "locks")})


def check_serial(exe, root, baseline):
    serial.seal()
    sequence = serial.replay.run(exe, root)
    original = shutil.copytree(serial.HOLDOUT / "project", root / "initial")
    modes = {mode: serial.lsp.check(exe, original, mode) for mode in serial.MODES}
    hardware = serial.circuits(exe, original, root, sequence)
    serial.seal()
    cases = {name: keys.collect(root / name, root / ("shared-"+name), baseline, exe)
             for name in ("initial", "modified")}
    return dict(sequence=sequence, lsp=modes, hardware=hardware), cases


def identity(root, version, *, manifest=None):
    info = json.loads((manifest or HERE / VERSIONS[version]).read_bytes())
    require(info == json.loads((root / "joint.json").read_bytes()) and
            digest(binary(root)) == info["compiler"] and source(root) == info["sources"] and
            digest(root / "src/project.rs") == info["project"], "wrong combined binary or sources")
    return info


def proofs(parts):
    return {name: {k: sha(encoded(value)) for k, value in entries.items()}
            for name, entries in parts.items()}


def run(root, revision, baseline, *, manifest=None):
    info = identity(root, revision, manifest=manifest)
    trial = binary(root)
    require(digest(baseline) == RC2 and serial.tools() == serial.UNIT_TRAVERSAL, "wrong tools")
    expected = reference()
    cross = edges.collect(dict(rc2=baseline, candidate=trial))
    require(cross.pop("programs") == dict(rc2=RC2, candidate=info["compiler"]), "wrong comparison")
    edges.verify(cross)
    require(cross == expected["cross"], "joint mixed sequence")
    with TemporaryDirectory() as tmp:
        systems = {name: compare(Design(name), trial, Path(tmp) / name) for name in SYSTEMS}
    require(systems == expected["systems"], "joint system outputs")
    with TemporaryDirectory(prefix="joint serial ") as tmp:
        observed, cases = check_serial(trial, Path(tmp), baseline)
    expected["serial"] = keys.expected_serial(expected["serial"], cases, info["compiler"])
    for k, value in observed.items():
        require(value == expected["serial"][k], f"joint multi-package {k}")
    require(identity(root, revision, manifest=manifest) == info and digest(baseline) == RC2
            and serial.tools() == serial.UNIT_TRAVERSAL, "tools changed")
    return dict(build=info, cases=cases, rc2=RC2, tools=serial.UNIT_TRAVERSAL,
                checks=proofs(dict(systems=systems, serial=observed, cross=cross)))


def verify(results, *, manifests=None):
    manifests = manifests if manifests is not None else {k: HERE / n for k, n in VERSIONS.items()}
    require(manifests and results.keys() == manifests.keys(), "missing combination")
    expected = reference()
    for revision, path in manifests.items():
        build = json.loads(path.read_bytes())
        cases = results[revision]["cases"]
        adjusted = keys.expected_serial(expected["serial"], cases, build["compiler"])
        ref = proofs(dict(expected, serial=adjusted))
        require(results[revision] == dict(build=build, cases=cases, rc2=RC2,
                                         tools=serial.UNIT_TRAVERSAL, checks=ref),
                f"incomplete joint replay for {revision}")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for arg in ("first", "bounded", "compiler", "out"):
        cli.add_argument("--"+arg, type=Path)
    args = cli.parse_args()
    if all(vars(args).values()):
        signal.signal(signal.SIGALRM, timeout)
        data = {k: run(getattr(args, k).resolve(), k, args.compiler.resolve()) for k in VERSIONS}
        verify(data)
        with args.out.open("xb") as stream:
            stream.write(gzip.compress(encoded(data), mtime=0))
    elif not any(vars(args).values()):
        verify(json.loads(gzip.decompress((HERE / "results.json.gz").read_bytes())))
    else:
        cli.error("provide all options, or none to verify the archive")
    print("Checked both joint trials against 96 edits, two systems and SerialPort.")
