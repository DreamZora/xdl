"""Post hoc diagnostic for the three names sharing a source-only Pipeline request."""
from itertools import product
from statistics import median

from ..stage72 import encode, require
from ..stage74 import order
from ..stage83legacy import read
from ..stage87mixed.__main__ import CPUS, LABELS, ROUNDS
from ..stage87mixed.report import guard, verify_samples
from . import HERE

NAMES = ("pipe", "event", "held")


def source_rows(data):
    def identities(name):
        return [data["inputs"][name]["files"]["Pipeline.xdl"], *data["timed"][name]["source"]]

    original = identities(NAMES[0])
    require(all(identities(name) == original for name in NAMES), "different source-only inputs")
    verify_samples(data)
    result = {}
    for cpu, name in product(CPUS, NAMES):
        rows = [r for r in data["samples"] if r["cpu"] == cpu and r["case"] == name]
        chunks = {}
        for label in LABELS:
            series = [(r["round"], r["timings"]["source"]) for r in rows if r["label"] == label]
            require([i for i, _ in series] == list(range(1, ROUNDS+1))
                    and all(v["response"] == original[2] for _, v in series), "incomplete source")
            chunks[label] = series
        points = {}
        for label, series in chunks.items():
            i, v = sorted(series, key=lambda row: row[1]["wall"])[96]
            place = order(0, i).index("test" if label == "fast" else label) + 1
            points[label] = dict(round=i, position=place, p50=median(t["wall"] for _, t in series),
                                 p95=v["wall"], first=v["first"], tail=v["tail"], cpu=v["cpu"],
                                 wait=v["wait"])
        by_label = {k: v["p95"] for k, v in points.items()}
        ceiling = max(by_label["base"], by_label["repeat"])
        result[f"{cpu}.{name}"] = dict(points=points, **guard(by_label), over={
            label: [i for i, v in series if 100*v["wall"] > 105*ceiling]
            for label, series in chunks.items()})
    return dict(identity=original, groups=result)


if __name__ == "__main__":
    print(encode(source_rows(read(HERE / "samples.json.gz"))).decode(), end="")
