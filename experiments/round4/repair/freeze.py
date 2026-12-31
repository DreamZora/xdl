"""Independent hashes of all source versions and public/private observations, before distribution."""
import argparse
from hashlib import sha256
import json

from ...evidence_output import new_report, save_report
from . import HERE, MODULES, material, vectors


def content(task, hidden):
    return "".join(json.dumps(row)+"\n" for row in vectors(task, hidden))


def freeze():
    record = {}
    for task in MODULES:
        original = material(task, sealed=True)
        current = material(task)
        if current != {k.removesuffix(".xdl")+".xum": v for k, v in original.items()}:
            raise ValueError(f"precommitted sources changed: {task}")
        item = {key: sha256(text.encode()).hexdigest() for key, text in original.items()}
        for key in ("public", "hidden"):
            rows = content(task, key == "hidden")
            item[key] = dict(samples=rows.count("\n"), sha256=sha256(rows.encode()).hexdigest())
        record[task] = item
    return record


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--json", type=new_report, metavar="NEW_FILE",
                     help="create a new snapshot instead of checking the sealed workloads")
    args = cli.parse_args()
    record = freeze()
    if args.json:
        save_report(args.json, json.dumps(record, sort_keys=True, indent=2)+"\n")
    elif record != json.loads((HERE/"frozen.json").read_text()):
        raise SystemExit("precommitted workloads changed")
    else:
        print("matched sealed workloads")


if __name__ == "__main__":
    main()
