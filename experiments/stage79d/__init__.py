"""Keep each independent pair intact including its own exclusion checks."""
import gzip
import json
from pathlib import Path

from ..evidence import read_json
from ..stage74.report import require
from ..stage79a import summarize as totals
from ..stage79a.report import observe
from ..stage79events.report import report

HERE = Path(__file__).resolve().parent
REVISION = "343c50a0352cfeb1de62cb68a3f2f7c0cd08dccb060bbf13f48e1cf1ba3dfded"


def read(path):
    return json.loads(gzip.decompress(path.read_bytes()))


def collect(folder=HERE):
    events = report(folder/"events")
    previous = read_json(REVISION, "experiments/stage79a/1.json.gz")
    output = []
    for i in (1, 2):
        row = read(folder/f"output/{i}.json.gz")
        for k in ("cases", "binaries"):
            require(row[k] == previous[k], "delivery inputs or artifacts changed")
        stats = observe(row)
        stats["timings"] = {k: table["total"] for k, table in totals(row).items()}
        output.append(stats)
    return dict(events=events, output=output)
