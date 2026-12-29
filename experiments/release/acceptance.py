"""Collect and re-derive independent release checks, keeping the two kits distinct."""
import argparse
import gzip
from pathlib import Path

from ..stage72 import digest, encode, require
from ..stage77.matrix import ARCHIVE, check_matrix
from ..stage83build import verify_quick
from ..stage83systems import check_edits, compare, read
from .build import HERE, RC


def smoke_command(work):
    return ["-m", "experiments.r7.run", "--compiler", f"{work}/dist/kit/xdl",
            "--json", f"{work}/mcu-short/short.json", "--quick"]


REPORT = HERE / "acceptance.json.gz"
# Stage 77 permits growth over RC1. Freeze the full report for this one source,
# including the other four executables, exact counts, aliases and Python groups.
MATRIX_SHA256 = "b993e8b2a00833a5c3c9bf1ad5bacffdda753f0ec83a610af519de0565efc6f4"
DEVICE = ("timing/stage69", "timing/stage69multi", "forward", "banked")
CHECKS = ("language", "edits", "mismatch", "quick", "timing", "forward", "banked")


def collect(root):
    require(all((root / (key + ".status")).read_text().strip() == "0" for key in CHECKS), "suite failure")
    samples = {k: read(root / k / "results.json") for k in (*DEVICE, "language", "edits")}
    quick = {k: read(root / "two" / (k + "-short") / "results.json") for k in ("mcu", "npu", "fpga")}
    quick["short"] = read(root / "two/mcu-short/short.json")
    short_run = quick["mcu"]["runs"]["short"]
    require(short_run["args"] == smoke_command((root / "two").resolve()), "unexpected test paths")
    short_run["args"] = smoke_command("$INSTALL")
    return dict(samples, quick=quick, mismatch=(root / "mismatch.log").read_text().splitlines(),
                f45=read(root / "one/f45.json"), isolation=read(root / "two/dist/isolation.json"))


def audit(data, info):
    meta, programs = info["package"], info["programs"]
    require(meta["version"] == "1.0.0" and meta["channel"] == "stable" and
            programs["static"] == meta["compiler"], "wrong channel or static compiler")
    sha = meta["compiler"]
    binary = dict(sha256=sha, version="xdl " + meta["version"])
    require(digest(encode(data["f45"])) == info["f45"] and data["f45"]["binaries"] == programs
            and data["f45"]["kit"] == meta["trial"] and data["f45"]["commit"] == meta["commit"],
            "wrong compiler receipt")
    isolation = read(RC / "isolation.json")
    isolation["transcript"][0]["output"] = digest(b"xdl 1.0.0\n")
    require(data["isolation"] == isolation and digest(encode(isolation)) == meta["isolation"], "isolation")
    old = read(RC / "f45.json")["binaries"]
    require(data["mismatch"] == ["static swap rejected by independent receipt",
            f'default {old["default"][:12]} rejected at --version',
            f'default {programs["orc"][:12]} rejected at E_TARGET',
            f'orc {programs["default"][:12]} rejected at E_TARGET'], "wrong-version controls")
    quick = data["quick"]
    require(quick["mcu"]["runs"]["short"]["args"] == smoke_command("$INSTALL"), "wrong command")
    require(all(quick[k]["runner_revision"] == meta["commit"] for k in ("mcu", "npu"))
            and quick["npu"]["tools"]["xdl"] == binary, "wrong smoke runner or tool")
    verify_quick(meta, **quick, version="1.0.0")
    lang = data["language"]
    ref = read(ARCHIVE / "language.json.gz")
    identity = dict(ref["identity"], commit=meta["commit"], version=binary["version"], receipt=info["f45"],
                    programs={k: programs[k] for k in ("static", "orc")})
    compare(lang, dict(ref, identity=identity), "language suites, feedback or tools")
    preview = read(ARCHIVE / "unified.json")["baseline"]["compiler"]
    check_edits(data["edits"], preview, sha)
    for name in DEVICE:
        expected = read(ARCHIVE / (name.replace("/", "-") + ".json.gz"))
        if name == "timing/stage69multi":
            expected["tools"]["xdl"] = binary
        else:
            expected["compiler"] = binary if name == "timing/stage69" else sha
        compare(data[name], expected, name)
    return dict(language=sorted(lang["suites"]), edits=sorted(data["edits"]["replay_ns"]),
                timing_and_memory=DEVICE, isolation=meta["commands"], mismatch=len(data["mismatch"]))


def verify_matrix(matrix, data, info):
    check_matrix(info["package"], info["f45"], matrix, f45=encode(data["f45"]))
    require(digest(encode(matrix)) == MATRIX_SHA256, "different 1.0 matrix")
    return {name: case["passed"] + case["rerun"] for name, case in matrix["profiles"].items()}


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--collect", type=Path)
    cli.add_argument("--matrix", type=Path)
    cli.add_argument("--out", type=Path)
    args = cli.parse_args()
    if bool(args.collect) != bool(args.out):
        cli.error("provide --collect and --out together")
    info = read(HERE / "build.json")
    data = collect(args.collect) if args.collect else read(REPORT)
    print(audit(data, info))
    if args.matrix:
        print(verify_matrix(read(args.matrix), data, info))
    if args.collect:
        encoded = encode(data)
        require(b"/home/" not in encoded and b"/tmp/" not in encoded, "local evidence paths")
        with args.out.open("xb") as stream:
            stream.write(gzip.compress(encoded, mtime=0))
