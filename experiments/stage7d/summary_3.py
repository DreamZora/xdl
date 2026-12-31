"""Audit one 7d.3 archive without running the measured toolchain."""

import argparse
import json
from pathlib import Path

from ..legacy_release import source as original
from . import long_session, orc_edits, orc_feedback, orc_measure, short, summary_2e

RUNS = ("replay", "edits", "feedback", "short", "session6", "session40")


def check(meta):
    replay, edits, feedback, pairs, *sessions = (meta[k] for k in RUNS)
    for name, measurement in meta.items():
        if any(measurement[key] != replay[key] for key in ("cpus", "kernel", "python", "processor")):
            raise ValueError(f"{name}: different environment")
    if (any(feedback[k] != replay[k] for k in ("compiler", "version", "time_sha256", "cases"))
            or feedback["standalone"] != pairs["candidate"]
            or pairs["versions"] != [feedback["version"]]*2
            or pairs["candidate"] == pairs["baseline"]
            or edits["probe"] == replay["probe"]):
        raise ValueError("mixed builds, probes or workloads")
    for session in sessions:
        if (session.get("engine") != "orc" or session["compiler"] != replay["compiler"]
                or session["version"] != replay["version"]):
            raise ValueError("wrong engine or CLI build for the ORC edit session")


def report(root):
    meta = {k: json.loads((root / f"{k}.json").read_text(),
                          object_pairs_hook=orc_measure.unique_fields) for k in RUNS}
    check(meta)
    orc_measure.summary(root / "replay.csv", source=original)
    print()
    orc_feedback.summary(root / "feedback.csv", source=original)
    print()
    orc_edits.summary(root / "edits.csv")
    runs = [long_session.validate(root / f"session{n}.csv") for n in (6, 40)]
    summary_2e.compare(*runs)
    for rows in runs:
        print()
        long_session.print_summary(rows)
    print()
    short.summary(root / "short.csv", source=original)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    report(parser.parse_args().root)
