"""Inspect three independent public data sources. Never build a device package."""

import argparse
import json
import lzma
import platform
import subprocess
import sys

from experiments.evidence_output import new_report, save_report
from . import artix, cyclone, titanium
from .common import Audit


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=new_report, required=True)
    args = parser.parse_args()
    targets = {}
    report = {
        "purpose": "public_input_checks",
        "revision": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
        "python": platform.python_version(),
        "targets": targets,
    }
    failed = False
    for target in (artix, cyclone, titanium):
        audit = Audit()
        result = targets[target.PART] = {
            "inputs": audit.inputs,
            "rejected": audit.rejections,
            "native_port": "not_run",
            "image_replay": "not_run",
        }
        try:
            result["sample"] = target.inspect(audit)
            result["input_check"] = "pass"
        except (ValueError, LookupError, EOFError, lzma.LZMAError, subprocess.CalledProcessError) as error:
            result["input_check"] = "fail"
            result["error"] = str(error)
            failed = True
        print(target.PART, result["input_check"], result.get("error", ""))
    save_report(args.report, json.dumps(report, indent=2) + "\n")
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
