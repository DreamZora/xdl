"""In-memory mutations only. These tests supply no compiler acceptance results."""
from copy import deepcopy
import unittest

from ..stage72mcu import expected, check
from . import CHANGED, MASK, RC1, ROOT, VERSION, digest, encode, read, verify_evidence, verify_quick


def fixture():
    release = read(RC1 / "release.json")
    cross = read(RC1 / "f45.json")
    isolation = read(RC1 / "isolation.json")
    package = read(RC1 / "unified.json")["package"]
    commit = "1" * 64
    for name in CHANGED:
        release["sha256"][name] = digest(name.encode())
    xdl = release["sha256"]["xdl"]
    cross["binaries"]["static"] = xdl
    cross["manifest"]["sha256"].update(xdl=xdl, **{MASK: release["sha256"][MASK]})
    for data in (package, cross["manifest"], release):
        data.update(version=VERSION, commit=commit)
    isolation["transcript"][0]["output"] = digest(f"xdl {VERSION}\n".encode())
    package.update(compiler=xdl, isolation=digest(encode(isolation)))
    cross["commit"] = commit
    return commit, package, release, cross, isolation


class Trial(unittest.TestCase):
    def test_identity_and_coverage(self):
        original = fixture()
        verify_evidence(*original)
        for index, path, value in [
            (1, "version", "1.0.0-rc.1"), (1, "commands", 34),
            (2, f"sha256.{MASK}", read(RC1 / "release.json")["sha256"][MASK]),
            (2, "sha256.extra", "a"*64),
            (3, "manifest.features", ["native"]), (3, "hardware", {}),
            (3, "binaries.orc", original[3]["binaries"]["default"]),
            (3, "summaries.static.samples", 1), (3, "quick", True),
            (4, "intentional_errors", 7),
        ]:
            with self.subTest(path=path):
                data = deepcopy(original)
                target = data[index]
                while "." in path and path not in target:
                    key, path = path.split(".", 1)
                    target = target[key]
                target[path] = value
                with self.assertRaises(ValueError):
                    verify_evidence(*data)

    def test_smoke(self):
        meta = fixture()[1]
        sha = meta["compiler"]
        base = dict(compiler_sha256=sha, static_verified=True, version="xdl "+VERSION, quick=True)
        mcu = dict(base, runs={"short": read(ROOT / "stage72mcu/candidate/results.json")["runs"]["short"]})
        short = expected("short", sha, base["version"], None)
        mcu["runs"]["short"].update(checked_sha256=check("short", short, sha, base["version"]),
                                     report_sha256=digest(encode(short)))
        npu = dict(base, status="short_only", engine="interpreter",
                   short=read(ROOT / "stage72npu/rc.json")["short"])
        fpga = dict(quick=True, binary=dict(sha256=sha, static=True, version=base["version"]),
                    package={k: meta[k] for k in ("commit", "version", "channel", "compiler", "sha256")},
                    short=dict(read(ROOT / "stage72fpga/candidate/results.json")["short"], compiler=sha))
        verify_quick(meta, mcu, npu, fpga, short)
        with self.assertRaises(ValueError):
            verify_quick(meta, dict(mcu, compiler_sha256="b"*64), npu, fpga, short)
        with self.assertRaises(ValueError):
            verify_quick(meta, dict(mcu, runs={}), npu, fpga, short)
        with self.assertRaises(ValueError):
            verify_quick(meta, mcu, dict(npu, short={}), fpga, short)
        with self.assertRaises(ValueError):
            verify_quick(meta, mcu, npu, dict(fpga, quick=False), short)
        missing = deepcopy(fpga)
        del missing["short"]["firmware"]["irq"]
        with self.assertRaises(ValueError):
            verify_quick(meta, mcu, npu, missing, short)
        wrong = deepcopy(mcu)
        wrong["runs"]["short"]["checked_sha256"] = "stale"
        with self.assertRaisesRegex(ValueError, "R7 cache"):
            verify_quick(meta, wrong, npu, fpga, short)
        short["tools"]["xdl_sha256"] = "stale"
        with self.assertRaisesRegex(ValueError, "xdl_sha256"):
            verify_quick(meta, mcu, npu, fpga, short)
