"""Independent hashes of all source versions and public/private observations, before distribution."""
from hashlib import sha256
import json

from . import HERE, MODULES, material, vectors


def content(task, hidden):
    return "".join(json.dumps(row)+"\n" for row in vectors(task, hidden))


def freeze():
    record = {}
    for task in MODULES:
        item = {key: sha256(text.encode()).hexdigest() for key, text in material(task).items()}
        for key in ("public", "hidden"):
            rows = content(task, key == "hidden")
            item[key] = dict(samples=rows.count("\n"), sha256=sha256(rows.encode()).hexdigest())
        record[task] = item
    return record


if __name__ == "__main__":
    (HERE/"frozen.json").write_text(json.dumps(freeze(), sort_keys=True, indent=2)+"\n")
