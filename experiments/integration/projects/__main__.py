"""Replay the existing engineering checks with the actual two development build trees."""
import argparse
import gzip
import json
from pathlib import Path
import signal
from tempfile import TemporaryDirectory

from xumi_tools.coverage import decode, require
from xumi_tools.project import encoded
from ..build import binary, identity
from ...stage74edits.measure import finish, launch, timeout
from ...stage83legacy import read
from ...stage86editor.run import run as pipe
from ...stage86edges import fingerprint, write
from ...stage86edits import Design, RC2, SYSTEMS, sha, wire
from ...stage86edits.measure import compare, exchange
from ...stage86latef.cases import edits
from ...stage86revision.__main__ import SUITES, invoke
from ...stage86rollback.__main__ import locks, schedule
from ...stage87cold import edges
from ...stage87long import isolated
from ...stage87long.run import release
from ...stage90resident import fingerprint as editor_hash
from . import ARCHIVE, FINAL, check_edits, check_joint, check_long, dense, joint, receipt_for, review


def disk_sessions(exe, steps):
    # The old collector also required instrumented executables. Only compare the
    # two public response streams here, without synthesizing any probe counters.
    frames = []
    with TemporaryDirectory() as tmp, launch(exe, tmp) as live:
        root = Path(tmp)
        previous = set()
        for step in steps:
            files, payload = step.files, wire(step.request)
            for path in previous - files.keys():
                (root / path).unlink()
            write(root, files)
            previous = files.keys()
            hot = exchange(live, payload)
            with TemporaryDirectory() as clean:
                write(Path(clean), files)
                with launch(exe, clean) as fresh:
                    cold = exchange(fresh, payload)
                    finish(fresh, not decode(cold)["ok"])
            frames.append([step.name, fingerprint([step.request, files]), sha(hot), sha(cold)])
        finish(live, True)
    return frames


def check_editor(exe, compiler):
    observed = pipe(exe)
    require(observed.pop("program") == compiler, "wrong editor compiler")
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        streams = {}
        for name, suite in SUITES.items():
            requests = [r for _, r in suite()]
            streams[name] = dict(hot=sha(b"".join(invoke(exe, root, requests))),
                                 cold=sha(b"".join(invoke(exe, root, [r])[0] for r in requests)))
        result = dict(editor=editor_hash(observed), revision=streams, locks=locks(exe, root / "locks"),
                      rollback=disk_sessions(exe, (s for s, _, _ in schedule())),
                      nested=disk_sessions(exe, edits()))
    check_edits(result)
    return result


def combined(rc2, exe, compiler):
    cross = edges.collect(dict(rc2=rc2, candidate=exe))
    require(cross.pop("programs") == dict(rc2=RC2, candidate=compiler), "wrong cross build")
    edges.verify(cross)
    with TemporaryDirectory() as tmp:
        systems = {name: compare(Design(name), exe, Path(tmp) / name) for name in SYSTEMS}
    with TemporaryDirectory(prefix="serial ") as tmp:
        serial, cases = joint.check_serial(exe, Path(tmp), rc2)
    proofs = joint.proofs(dict(systems=systems, serial=serial, cross=cross))
    result = dict(cases=cases, checks=proofs, hardware=serial["hardware"])
    check_joint(result, compiler)
    return result


def collect(root, *, production=False):
    build = identity(root, production=production)
    require(build == receipt_for(production), "different archived build")
    rc2, exe = (binary(root, role) for role in "AB")
    compiler = build["programs"]["B"]
    result = dict(build=build, tools=joint.serial.tools())
    require(result["tools"] == joint.serial.UNIT_TRAVERSAL, "editor identity")
    signal.signal(signal.SIGALRM, timeout)
    result["edits"] = check_editor(exe, compiler)
    print("PipeAdd, lock recovery and mixed edits verified", flush=True)
    result["dense"] = dense.collect(rc2, exe)
    print("Dense graphs", dense.verify(result["dense"], compiler)["risks"], flush=True)
    with TemporaryDirectory() as tmp:
        result["session"] = dict(paired=release(Path(tmp), exe), isolated=isolated.collect(exe))
    print("Long sessions", check_long(result["session"], compiler)["outcomes"], flush=True)
    result["joint"] = combined(rc2, exe, compiler)
    require(identity(root, production=production) == build and joint.serial.tools() == result["tools"],
            "build changed")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work", type=Path, help="freshly built A and B trees")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--production", action="store_true")
    args = parser.parse_args()
    args.out = args.out or (FINAL if args.production else ARCHIVE)
    if args.work:
        require(not args.out.exists() and args.out.suffix == ".gz", "choose a new .gz archive")
        report = collect(args.work.resolve(strict=True), production=args.production)
        review(report, production=args.production)
        with args.out.open("xb") as stream:
            stream.write(gzip.compress(encoded(report), mtime=0))
    print(json.dumps(review(read(args.out), production=args.production), indent=2))


if __name__ == "__main__":
    main()
