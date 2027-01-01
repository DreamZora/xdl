"""Recheck the original failing images with today's decoder and the source run's oracle."""
import os
from pathlib import Path
import sys
import traceback

from experiments.evidence import read_bytes, read_json, snapshot
from experiments.stage181.native import check, connect
from experiments.stage197.reference import SEEDS, require
from .replay import Image, decode

SOURCE = "7ecc696481a4ee67366abedc12fc72d2a3db3a110e67de41b397809c92d26a64"
ARCHIVE = Path("experiments/stage197/evidence/53179155572")
ORACLE = Path("experiments/stage181")


def disconnect(decoded, pins, active):
    # Select a real mux reached by the RAM trace, not a fixed fixture position.
    # The upstream local select values are 1..3; an absent field reads as 0.
    view = Image(decoded.read_text(), check.signature(pins))
    view.wiring.edge_select()
    key = next(k for k in active if k[2] == "BES.CPE_PINY1_int")
    loc, selector = connect.setting(*key[:2], "BES.PINY1_SEL")
    expected = view._origin(key)
    value = view.tiles[loc].pop(selector)
    try:
        view._origin(key)
    except ValueError as error:
        rejection = str(error)
        require(rejection == f"{key}: expected one selected driver, got []", rejection)
    else:
        raise AssertionError("edge input without active selector was accepted")
    finally:
        view.tiles[loc][selector] = value
    require(view._origin(key) == expected, "restored edge selects a different source")
    return dict(tile=loc, field=selector, value=value, rejected=rejection, restored=expected)


def main():
    out = Path(sys.argv[1])
    out.mkdir()
    candidate = os.environ["GITHUB_SHA"]
    env = read_json(candidate, ARCHIVE / "environment.json")
    require(env["revision"] == SOURCE and env["run"] == "53179155572", "wrong original sample")
    result = dict(candidate=candidate, original=SOURCE, samples={}, failures={})
    with snapshot(SOURCE, ORACLE / "masked_bank_tb.v", ORACLE / "native/masked_bank.pins.json") as root:
        sources = root / ORACLE
        pins = sources / "native/masked_bank.pins.json"
        for seed in SEEDS:
            image = out / f"external-{seed}.bit"
            raw = read_bytes(candidate, ARCHIVE / f"failed-masked_bank-A-{seed}/image.bit")
            with image.open("xb") as stream:
                stream.write(raw)
            work = out / f"seed-{seed}"
            try:
                recovered = decode(image, pins, "masked_bank", work, sources=sources)
                edges = recovered["edge_inputs"]
                require((101, -2, "BES.CPE_PINY1") in edges,
                        "missing bottom edge source")
                recovered["fault"] = disconnect(work / "decoded.txt", pins, edges)
                result["samples"][seed] = recovered
                print(seed, recovered["result"], recovered["fault"], flush=True)
            except Exception as error:
                result["failures"][seed] = repr(error)
                traceback.print_exc()
    check.save(out / "edge.json", result)
    require(not result["failures"], result["failures"])


if __name__ == "__main__":
    main()
