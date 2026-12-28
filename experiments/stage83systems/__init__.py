"""Offline verification for the RC2 system, configuration and editing suites."""
import gzip
import json
from pathlib import Path

from ..stage6a.oracle import _unique_object
from ..stage72 import digest, require
from ..stage72fpga import archive as fpga
from ..stage72mcu import archive as mcu
from ..stage72npu import compare, check_board, check_extra
from ..stage72npu.test_archive import observables
from ..stage72scale.compare import compare as compare_scale
from ..stage73.__main__ import stable
from ..stage77.__main__ import collect
from ..stage77.matrix import ARCHIVE, check_matrix

HERE = Path(__file__).resolve().parent


def read(path):
    data = path.read_bytes()
    return json.loads(gzip.decompress(data) if path.suffix == ".gz" else data,
                      object_pairs_hook=_unique_object)


def check_edits(row, preview, target):
    require(row["programs"] == dict(baseline=preview, candidate=target), "edit programs")
    require(set(row["replay_ns"]) == set("ABCD"), "edit rounds")
    for durations in row["replay_ns"].values():
        require(durations.keys() == row["programs"].keys() and
                all(type(n) is int and n > 0 for n in durations.values()), "edit times")
    compare(stable(row), stable(read(ARCHIVE/"edit_trials.json.gz")), "edit observations")


def check_devices(root, binary):
    for name in ("timing/stage69", "timing/stage69multi", "forward", "banked"):
        previous = read(ARCHIVE/(name.replace("/", "-")+".json.gz"))
        if name == "timing/stage69":
            previous["compiler"] = binary
        elif name == "timing/stage69multi":
            previous["tools"]["xdl"] = binary
        else:
            previous["compiler"] = binary["sha256"]
        compare(read(root/name/"results.json"), previous, name)


def check_npu(root, binary):
    row = read(root/"results.json")
    previous = read(HERE.parent/"stage72npu/rc.json")
    require(row["tools"]["xdl"] == binary and row["version"] == binary["version"], "NPU version")
    require(row["recovery"]["compiler_sha256"] == row["compiler_sha256"] == binary["sha256"],
            "NPU program")
    raw = read(root/"raw.json.gz")
    require(raw.keys() == previous["evidence"].keys() and
            {k: digest(data.encode()) for k, data in raw.items()} == row["evidence"], "NPU logs")

    def parsed(key):
        return json.loads(raw[key+".json"], object_pairs_hook=_unique_object)

    sha = binary["sha256"]
    compare(check_board(parsed("board"), sha), row["projects"], "NPU board")
    compare(check_board(parsed("poll"), sha, quick=True), row["short"], "NPU short")
    for key, value in check_extra(parsed("cache"), parsed("recovery"), sha).items():
        compare(value, row[key], "NPU "+key)
    # The harness must match the frozen revision. RC1 predates its offline archive test.
    require(all(row["runner"][k] == v for k, v in previous["runner"].items()), "NPU runner")
    previous["runner"] = row["runner"]
    compare(observables(row), observables(previous), "NPU")


def audit(root):
    identity = read(root/"identity.json")
    meta = identity["one"]
    previous = read(ARCHIVE/"unified.json")
    require(identity == dict(one=meta, two=meta, rc1=previous["package"], preview=previous["baseline"])
            and meta["version"] == "1.0.0-rc.2" and meta["channel"] == "release-candidate",
            "release identities")
    sha = meta["compiler"]
    binary = dict(sha256=sha, version="xdl "+meta["version"])
    joined = collect(root, meta)
    hashes = joined["reports"]
    matrix = root/"matrix/results.json"
    check_matrix(meta, hashes["f45"], read(matrix), f45=(root/"f45.json").read_bytes())
    hashes["matrix"] = digest(matrix.read_bytes())
    for name, version in (("prior", "rc1"), ("edits", "one")):
        path = root/name/"results.json"
        check_edits(read(path), identity["preview"]["compiler"], identity[version]["compiler"])
        hashes[name] = digest(path.read_bytes())
    language = read(root/"language/results.json")
    reference = read(ARCHIVE/"language.json.gz")
    require(language["identity"]["version"] == binary["version"], "language version")
    for field in ("suites", "feedback"):
        compare(language[field], reference[field], "language "+field)
    compare(language["identity"]["tools"], reference["identity"]["tools"], "language tools")
    for name in ("npu", "mcu"):
        report = read(root/name/"results.json")
        require(report["runner_revision"] == meta["commit"] and report["version"] == binary["version"],
                name+" revision")
    check_npu(root/"npu", binary)
    mcu.audit(root/"mcu", sha)
    board = fpga.audit(root/"fpga")
    require(board["binary"]["version"] == binary["version"] and not fpga.compare(
        read(HERE.parent/"stage72fpga/candidate/results.json"), board)["netmap_changed"], "R8 mapping")
    check_devices(root, binary)
    compare_scale(read(HERE.parent/"stage72scale/rc.json"), read(root/"scale.json"))
    for name in ("npu", "mcu", "fpga"):
        hashes[name+"_raw"] = digest((root/name/"raw.json.gz").read_bytes())
    hashes["identities"] = digest((root/"identity.json").read_bytes())
    return joined
