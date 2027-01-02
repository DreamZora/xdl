"""Read user timing exports, cross-check against frozen samples and publish only aggregates."""
from collections import Counter
from decimal import Decimal
import json
from pathlib import Path
import re

from frames import check, parse
from readback import reject
from reports import inspect, phases

ROOT = Path("/new/td")
PERIOD = 41666


def ps(number):
    ticks = Decimal(number)*1000
    check(ticks == int(ticks), "sub-ps resolution")
    return int(ticks)


def identity(result):
    record = json.loads(Path("/new/sample.json").read_text())
    check(record["steps"][0]["exit_code"] == 0, "TD exit")
    log = Path("/new/td.log").read_text(errors="replace")
    sample = json.loads(Path("/archive/sample.json").read_text())
    pilot = json.loads(Path("/pilot/sample.json").read_text())
    record["case"] = pilot["case"]
    check(record["case"].items() <= sample["case"].items(), "archived design or preset")
    phases(ROOT, record)
    inspect(ROOT, record, {p["name"]: (p["direction"], p["pin"], p["standard"])
                           for p in sample["io"]}, log)
    for key in ("build", "gate_sync_cells", "resources", "route_input", "sta", "io"):
        check(record[key] == sample[key] == pilot[key], "changed "+key)
    frames = parse((ROOT/"design.bit").read_bytes(), "yadan_blink")
    for label in ("archive", "pilot"):
        check(frames == parse(Path("/", label, "td/design.bit").read_bytes(), "yadan_blink"),
              "different routed payload")

    def body(path):
        text = path.read_text()
        return text[text.index("Pnl Version:"):]

    check(body(ROOT/"design.pnl") == body(Path("/pilot/td/design.pnl")), "placement or wiring")
    result.update(build=record["build"], frames=len(frames), sta=record["sta"],
                  board="not_run", signoff="incomplete")


def timing(text):
    endpoints = re.findall(r"^(Max|Min)\s+: .*? (\d+) Total Endpoints", text, re.M)
    check(endpoints == [("Max", "41"), ("Min", "41")], "endpoint counts")
    checks = Counter(re.findall(r"^Check Type\s+: (\w+)", text, re.M))
    check(checks == {"setup":10, "hold":3, "removal":7}, "summary path counts")
    return dict(reported_per_side=41, expanded=checks)


if __name__ == "__main__":
    result = {}
    try:
        identity(result)
        result["default"] = timing((ROOT/"final.rpt").read_text())
    finally:
        print(json.dumps(result, indent=2))
