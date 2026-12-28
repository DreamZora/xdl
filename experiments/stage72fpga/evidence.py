"""Pin historical inputs and retain the exact age and limits of the device evidence."""
from pathlib import Path

from . import HERE, digest, load, require

PINS = {
    "r8/results.json": "a9cf690998c1767bc4f55c473f912f845155bef5f41203a3dc332ae91c313a30",
    "r8/hardware/results.json": "d6346032a8d0f429114cddfaacb121fe5c521ab6aa9a61c65861fb5515917159",
    "r8/hardware/faults.json": "d659b282dc3cd792d92f1d8441252a1c53de4c2579f5d77d48be6ea18ec19235",
    "r8/firmware/boot.hex": "13c795638c06f5c97da7590f86a3b1a9b0c7f622d60253511840219ab9fac2b9",
    "stage33a/results.json": "1794775884bb4f5b277d1ce161c2beee76e6e1bf98752642007bbd4b4c41c282",
    "stage33b/results.json": "10d23a5445209f0d64c2405884de6d153868d9c0f00324edfa2868ab3ea577e5",
}


def inputs():
    for path, sha in PINS.items():
        require(digest(HERE.parent / path) == sha, f"changed reference {path}")
    return PINS


def devices(work, invocation):
    proofs = {}
    for name, chip in (("ecp", "ecp5/chipdb-85k.bin"), ("ice", "ice40/chipdb-1k.bin")):
        info = load(work / name / "results.json")
        db = Path(invocation[name+"_root"]) / "share/nextpnr" / chip
        proofs[name] = dict(database=digest(db), tools=info["tools"])
    proofs["ecp"]["files"] = load(work / "ecp/results.json")["files"]
    warnings = {}
    for case in ("nominal", "swap", "fast"):
        path = work / "ice" / case
        warnings[case] = [line for log in ("route.log", "structural.log")
                          for line in (path / log).read_text().splitlines()
                          if line.lower().startswith("warning:")]
        require(len(warnings[case]) == 1 and "limited support for tri-state" in warnings[case][0],
                f"different HX1K warnings {case}")
    proofs["ice"]["warnings"] = warnings
    return proofs


def validate(result):
    """Fail on a missing view, lost observability or an unrelated compiler."""
    compiler = result["binary"]["sha256"]
    require(result["references"] == inputs() and result["short"]["compiler"] == compiler,
            "different firmware or package")
    if "package" in result:
        require(result["binary"]["static"] and not result["binary"]["development"]
                and result["package"]["compiler"] == compiler, "noncandidate compiler")
    if result["quick"]:
        require(set(result["costs"]) == {"short"}, "short run only")
        return
    require(set(result["costs"]) == {"short", "machine", "hardware", "ice", "ecp"}, "missing execution")
    for cost in result["costs"].values():
        require(cost["elapsed_ns"] > 0 and cost["peak_kib"] > 0, "invalid measurement")
    require(result["machine"]["compiler"] == result["provenance"]["ecp"]["tools"]["compiler"] ==
            result["provenance"]["ice"]["tools"]["sha256"]["compiler"] == compiler, "mixed binaries")
    hw = result["hardware"]
    require(set(hw["targets"]) == {"sv", "v", "rtlil", "gates"}
            and hw["exports"]["sv"]["sha256"] == result["ecp"]["rtl"], "wrong design exports")
    expected = load(HERE.parent / "r8/hardware/results.json")
    for key, row in hw["targets"].items():
        require(row["raw"]["sha256"] == row["mapped"]["sha256"] == expected["observed"]["trace_sha256"],
                f"different {key} pin trace")
        require(row["guards"] == (dict(fifo=32, ram=8192) if key == "gates" else dict(fifo=8, ram=32)),
                f"incomplete {key} guards")
    device = load(HERE.parent / "stage33a/results.json")
    require(result["ecp"]["pins"] == device["simulation"]["packed"]
            and result["ecp"]["raw"] == device["raw"], "wrong ECP5 adaptation")
    cases = load(HERE.parent / "stage33b/results.json")["cases"]
    for key, record in cases.items():
        image = result["ice"]["cases"][key]
        require(image["bitstream"] == record["sha256"]["pins.bin"]
                and image["first"] == record["decoded_first_mismatch"]
                and image["decoded"] == record["sha256"]["decoded.log"],
                f"wrong {key} configuration or first difference")
