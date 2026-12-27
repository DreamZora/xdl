"""Cover every supported width and lane count separately from the full circuit runs."""
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from . import select, word
from .runner import prepare, simulate, vectors_text


def sweep(exe):
    checks = {}
    with TemporaryDirectory(prefix="xdl-code-width-") as tmp:
        work = Path(tmp)
        for name, examples in (
            ("Word", (word(w) for w in range(1, 65))),
            ("Select", (select(n, 3) for n in range(1, 17))),
            ("Wide", [select(16, 65, wide=True)]),
        ):
            cmd, _ = prepare(work, exe, "Select" if name == "Wide" else name)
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
