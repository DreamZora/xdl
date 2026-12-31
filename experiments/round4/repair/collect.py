"""Archive issued snapshots after the submission window closes. Never run participant code."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from . import ORDER, material
from .__main__ import prepare
from .score import PHASES


def collect(name, issued, folder, compiler):
    log = [json.loads(line) for line in (issued/"session.jsonl").read_text().splitlines()]
    actions = [x["action"] for x in log]
    if actions[0] != "start" or actions.count("start") != 1:
        raise ValueError(f"incorrect start log {name}")
    checks = {"before": 0, "after": 0}
    phase = "before"
    start = cursor = log[0]["start_ns"]
    folder.mkdir(parents=True, exist_ok=False)
    with TemporaryDirectory() as tmp:
        ref = Path(tmp)/"fresh"
        prepare(name, ref, compiler)
        base = material(name.split("-")[0])
        unexpected = {f.name for f in issued.iterdir()} - {p.name for p in ref.iterdir()}
        drift = sorted(p.name for p in ref.iterdir() if p.name not in base
                       and p.read_bytes() != (issued/p.name).read_bytes())
        record = dict(started_ns=start, feedback=(issued/"feedback.txt").read_text(), changed_tools=drift,
                      extra_files=sorted(unexpected-{"session.jsonl", *PHASES}), submitted={}, checks=[])
    wait = 0
    for event in log:
        action, begin, end = (event[k] for k in ("action", "start_ns", "end_ns"))
        if not cursor <= begin <= end or phase == "finished":
            raise ValueError(f"invalid session chronology for {name}")
        cursor = end
        if action == "check":
            checks[phase] += 1
            wait += end-begin
            record["checks"].append(dict(phase=phase, elapsed_ns=end-start, tool_ns=end-begin,
                                         feedback=event["output"]))
        elif action in PHASES:
            if (action == "first") != (phase == "before"):
                raise ValueError(f"invalid submission order {name}")
            phase = "after" if action == "first" else "finished"
            digests = {}
            for filename, text in base.items():
                copy = (issued/action/filename).read_bytes()
                digests[filename] = sha256(copy).hexdigest()
                if copy != text.encode():
                    (folder/action).mkdir(exist_ok=True)
                    (folder/action/filename).write_bytes(copy)
            record["submitted"][action] = dict(elapsed_ns=end-start, tool_ns=wait, sha256=digests)
        elif action != "start":
            raise ValueError(f"unrecognized event {action}")
    if checks["before"] > 3 or checks["after"] > 1:
        raise ValueError(f"check budget exceeded by {name}")
    (folder/"session.json").write_text(json.dumps(record, indent=2, ensure_ascii=False)+"\n")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("issued", type=Path)
    cli.add_argument("answers", type=Path)
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    args = cli.parse_args()
    for name in ORDER:
        collect(name, args.issued/name, args.answers/name, args.compiler.resolve(strict=True))


if __name__ == "__main__":
    main()
