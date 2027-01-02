"""Retain negative endpoint controls, including TD dropping nets."""
from collections import Counter
import json
from pathlib import Path
import re

from frames import check
import omissions
from pins import changes
import pin_controls
from readback import payload


def body(text):
    return text[text.index("Pnl Version:"):]


def main():
    summary = {}
    for group, generate in (("pins",pin_controls.edits), ("omissions",omissions.edits)):
        record = summary[group] = {}
        for tag in ("training-2","training-3","test-2","test-3"):
            counts = record[tag] = {}
            source = body(Path("/"+tag+".pnl").read_text())
            base = payload(Path("/"+tag+".bit").read_bytes())
            for key, text in generate(tag,source):
                job = tag+"_"+key
                plan = Path("/plans",group,job,job+".pnl")
                check(plan.read_text()==text, "request changed")
                root = Path("/observed",group,job,job)
                check(json.loads((root/"sample.json").read_bytes())["steps"][0]["exit_code"]==0,"status")
                image = payload((root/"td/design.bit").read_bytes())
                received = body((root/"td/check.pnl").read_text())
                log = (root/"td.log").read_text(errors="replace")
                messages = re.findall("warning:|error:",log,re.I)
                drift = received != text
                if group == "omissions" or key in ("base","restore"):
                    check(not drift and not messages, "unrelated change")
                count = len(changes(image,base))
                if key in ("base","restore"):
                    check(not count, "rollback")
                counts[key] = dict(changed=count, diagnostics=len(messages), drift=drift)
    print(json.dumps(summary,indent=2))


if __name__ == "__main__":
    main()
