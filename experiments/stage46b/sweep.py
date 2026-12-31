"""Cover every supported width and lane count separately from the full circuit runs."""
from dataclasses import replace
from itertools import combinations
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from . import select, word, word_outputs
from .runner import prepare, simulate, vectors_text


def collisions(w):
    rows = []
    for i, j in combinations(range(w), 2):
        v = (1 << i) | (1 << j)
        rows.append((dict(data_in=v, index=i), word_outputs(w, v, i)))
    return replace(word(w), vectors=rows)


def sweep(exe):
    checks = {}
    with TemporaryDirectory(prefix="xumi-code-width-") as tmp:
        work = Path(tmp)
        for name, examples in (
            ("Word", (word(w) for w in range(1, 65))),
            ("Pairs", (collisions(w) for w in range(2, 65))),
            ("Select", (select(n, 3) for n in range(1, 17))),
            ("Wide", [select(16, 65, wide=True)]),
        ):
            cmd, _ = prepare(work, exe, "Select" if name in ("Wide", "Select") else "Word")
            count = total = 0
            log = sha256()
            for case in examples:
                args = list(cmd)
                for k, v in case.params.items():
                    args.extend(["-P", f"{k}={v}"])
                data = vectors_text(case)
                log.update(data.encode())
                (work/"vectors.jsonl").write_text(data)
                simulate(work, args, case, "interpreter", None)
                count += 1
                total += len(case.vectors)
            checks[name] = dict(configurations=count, samples=total, sha256=log.hexdigest())
    return checks
