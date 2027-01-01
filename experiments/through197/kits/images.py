"""Check delivered bytes and replay the four variants of the audit circuit per kit."""
from argparse import ArgumentParser
from pathlib import Path

from experiments.stage183.physical import native_images as native
from experiments.through183.images import FILES, RECEIPTS, verify

SEEDS = (1, 7, 41)


def compare(base, static, family):
    if family == "ice40":
        rows = [Path("native", part, design, str(seed), "native")
                for part in ("hx1k", "hx8k", "up5k") for design in ("counter", "workload")
                for seed in SEEDS]
    else:
        rows = [Path("native", design, str(seed))
                for design in ("pulse_count", "masked_bank") for seed in SEEDS]
    for path in rows:
        for filename in FILES:
            lhs, rhs = base / path / filename, static / path / filename
            native.require(lhs.read_bytes() == rhs.read_bytes(), (family, path, filename))
    return [str(path) for path in rows]


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("family", choices=("ice40", "gatemate"))
    for name in ("default", "static", "out"):
        parser.add_argument(name, type=Path)
    options = parser.parse_args()
    root = options.out
    part = "hx8k" if options.family == "ice40" else "ccgm1a1"
    ordinary = compare(root / "default/evidence", root / "static-orc/evidence", options.family)
    # Generate once through the public paired runner. For this candidate the
    # historic byte check is followed by fresh decoding of *both* sets.
    builds = {"default": options.default, "static-orc": options.static}
    work = root / "audit"
    cases = verify(part, builds, work)
    for build in builds:
        for case in cases:
            seed, variant = case["seed"], case["variant"]
            path = work / build / str(seed) / variant
            print(part, build, seed, variant, flush=True)
            replay = native.replay(part, path)
            graph = native.graph(part, path, seed)
            control = native.replay(part, path, wrong=True) if variant in native.FIRST else None
            case[build] = dict(replay=replay, graph=graph, control=control)
        native.record(work / build / "mixed.json", native.mixed_report(part, work / build / "41", 41))
    native.require(len(cases) == 12, part)
    native.record(root / "paired.json", dict(ordinary=ordinary, audit=cases, matched=FILES,
                                              images_per_kit=len(ordinary) + len(cases),
                                              prior_receipts=RECEIPTS, board="not_run", signoff=False))


if __name__ == "__main__":
    main()
