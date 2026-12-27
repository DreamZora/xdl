"""Show P50, nearest-rank P95 and median absolute deviation in milliseconds."""
import json
from math import ceil
from pathlib import Path
from statistics import median
from sys import argv


def describe(samples):
    center = median(samples)
    tail = sorted(samples)[ceil(.95 * len(samples)) - 1]
    mad = median(abs(ns - center) for ns in samples)
    return "/".join(f"{n / 1e6:.3f}" for n in (center, tail, mad))


def main(path):
    data = json.loads(path.read_text())
    print("P50/P95/MAD (ms)")
    for name, samples in data["postprocess_ns"].items():
        print(name, len(samples), describe(samples))
    for name in data["order"]:
        item = data["versions"][name]
        print(name, item["rounds"], "cold warm")
        for operation in ("check", "replay", "fault", "repair"):
            pair = item["times_ns"][operation]
            print(operation, describe(pair["cold"]), describe(pair["warm"]))
        print(name, item["cold_rounds"], "CLI peak RSS (KiB)")
        for output in item["order"]:
            cli = item["cold"][output]
            print(output, describe(cli["ns"]), max(cli["peak_kib"]))


if __name__ == "__main__":
    main(Path(argv[1]) if len(argv) > 1 else Path(__file__).with_name("cost.json"))
