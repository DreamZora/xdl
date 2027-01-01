"""Run the skill's exact HX1K example in the isolated producer."""
import json
from pathlib import Path
import re
import shutil
import sys
from tempfile import TemporaryDirectory

from experiments.evidence_output import new_report, save_report
from experiments.stage175.native.run import implement
from experiments.stage175.native.verify import require


def run(exe, devices, out):
    skill = Path(__file__).resolve().parents[2] / ".agents/skills/xumi"
    text = (skill / "references/implement.md").read_text()
    pins = re.search(r"```json\n(.*?)\n```", text, re.S)[1]
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        shutil.copytree(skill / "assets/blink", root / "assets/blink")
        save_report(new_report(root / "pins.json"), pins)
        implement(exe, devices / "hx1k-tq144", root, "assets/blink/blink.xum", out,
                  1, "--timing", "assets/blink/board.xumt")
    report = json.loads((out / "report.json").read_bytes())
    require(report["resources"]["dff"] == 25 and report["pins"] == json.loads(pins)["pins"]
            and report["implementation"] == "native" and report["timing"] == "not_verified",
            "expected 24 bits of half-period state, one LED register and explicit pin bindings")
    print("Independent skill fixture: HX1K, 50 MHz / 2 Hz, 25 physical registers")


if __name__ == "__main__":
    run(*(Path(a) for a in sys.argv[1:]))
