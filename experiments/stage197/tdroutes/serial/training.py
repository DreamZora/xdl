"""Re-evaluate the frozen 108-layout candidates without mounting the serial target."""
from collections import Counter
import json
from pathlib import Path

from frames import check
import gaps
import learn


def review(report):
    files = json.loads(Path("/files.json").read_bytes())
    training = json.loads(Path("/candidate.json").read_bytes())
    check(len(set(files))==len(files)==71 and len(set(training["files"]))==108 and
          set(files).isdisjoint(training["files"]) and
          "yadan_monitor/timing-23" not in files+training["files"],"layout split")
    profiles, locate = gaps.install()
    unknown = learn.count(Path("/images"),files,profiles,locate,report)
    confirmed = []
    results = Counter()
    for name,source,code in training["selected"]:
        check(tuple(source) not in profiles[name], "already present")
        records = unknown[name,tuple(source)]
        outcome = learn.stable(records,2)
        if any(sample!=tuple(code) for _,_,sample in records):
            outcome = "mismatch"
        results[outcome] += 1
        if outcome=="repeated":
            confirmed.append([name,source,code])
    learn.save("extended.json",confirmed)
    report.update(excluded="yadan_monitor/timing-23",proposals=len(training["selected"]),outcomes=results)


if __name__=="__main__":
    report = {}
    try:
        review(report)
    finally:
        print(json.dumps(report,indent=2))
