"""Recheck the distinct passing edits on three configurations after collection."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path

from experiments.stage72 import require
from ..judge import verify
from experiments.holdout import archived


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path, help="absolute or relative path to the ORC kit's xumi")
    args = parser.parse_args()
    exe = args.compiler.resolve(strict=True)
    with archived(Path(__file__).resolve().parent) as here:
        replay(exe, here)


def replay(exe, here):
    groups = {}
    for edition in ("original", "revised"):
        for line in (here / edition / "attempts.jsonl").read_text().splitlines():
            job = json.loads(line)
            for event in job["events"]:
                if event["action"] != "submit" or not event["passed"] or not event["independent"]["ok"]:
                    continue
                path = Path(edition) / job["id"] / str(event["number"])
                files = tuple((f.name, f.read_bytes()) for f in sorted((here / path).glob("*.xum")))
                require(files, path)
                groups.setdefault((job["domain"], job["task"], files), []).append(str(path))

    def assess(item):
        (domain, task, _), paths = item
        result = verify(exe, domain, task, here / paths[0], orc=True, hardware=True)
        require(result["ok"], (paths, result.get("error")))
        # The fabric feature also reports an independent arbiter probe.
        field = "costs" if domain == "fabric" else "hardware"
        configs = [v[field] for v in result["checks"].values() if isinstance(v, dict) and field in v]
        require(len(configs) == 3 and all(set(c) == {"v", "sv", "rtlil", "gates"}
                                          for c in configs), paths)
        return dict(domain=domain, task=task, paths=paths, checks=result["checks"])

    require(sum(map(len, groups.values())) == 18, "missing qualified answer")
    with ThreadPoolExecutor(3) as workers:
        for data in workers.map(assess, groups.items()):
            print(json.dumps(data, sort_keys=True), flush=True)


if __name__ == "__main__":
    main()
