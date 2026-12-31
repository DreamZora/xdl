"""Stage 27 semantic queries and checked replay."""
import json

from experiments.round4 import repair


def fixture(root, task):
    files = repair.material(task)
    for name, text in files.items():
        (root/name).write_text(text)
    data = root/"public.jsonl"
    data.write_text("".join(json.dumps(row)+"\n" for row in repair.vectors(task, False)))
    top, *libs = files
    patches = {root/p.with_suffix(".xum").name: p for p in sorted((repair.HERE/"answers"/f"{task}-plain"/"first").glob("*.xdl"))}
    return dict(top=root/top, libs=[root/p for p in libs], sim=data), patches
