"""Balanced per-depth comparisons for five outputs of the same RAM workload."""
from hashlib import sha256
from pathlib import Path
from statistics import median

from ..stage39b.shared import DEPTHS, VARIANTS, require


HERE = Path(__file__).resolve().parent
FEATURES = ("default", "forward", "word")
ROUNDS = 20
FIELDS = ("build", "emit", "reuse", "edit", "restore", "diagnostic", "recovery",
          "plan", "model", "first", "replay", "cli_emit", "cli_sim")


def config(label):
    build = {"forward_sv": "forward", "forward_il": "word"}.get(label, "default")
    return build, "sv" if label.endswith("_sv") else "rtlil"


def schedule(rounds):
    for i in range(rounds):
        shift = i % len(VARIANTS)
        order = VARIANTS[shift:]+VARIANTS[:shift]
        if i // len(VARIANTS) % 2:
            order = order[::-1]
        for depth in DEPTHS[i % 3:]+DEPTHS[:i % 3]:
            for label in order:
                yield i, depth, label


def digest(file):
    return sha256(file.read_bytes()).hexdigest()


def summarize(rows, cases, rounds):
    require([(r["round"], r["depth"], r["variant"]) for r in rows] == list(schedule(rounds)),
            "missing, misordered or repeated sample")
    result = {}
    for depth in DEPTHS:
        for label in VARIANTS:
            key = f"{depth}/{label}"
            case = cases[key]
            require(case["samples"] == depth*6+4 and case["error"] == "E_NAME"
                    and not case["profile"] and not case["debug"]
                    and case["sha256"] != case["edit_sha256"], key)
            build, _ = config(label)
            require((case["sv_forward"], case["word_forward"]) == (build == "forward", build == "word"),
                    f"wrong build {key}")
            selected = [r for r in rows if r["depth"] == depth and r["variant"] == label]
            metrics = {}
            for field in (*FIELDS, "rss_kib"):
                values = sorted(r[field] for r in selected)
                require(values[0] > 0, field)
                metrics[field] = dict(p50=median(values), p95=values[(95*rounds+99)//100-1])
            result[key] = metrics
        peers = [cases[f"{depth}/{label}"] for label in VARIANTS]
        for k in ("trace", "image", "cli_output"):
            require(len({case[k] for case in peers}) == 1, f"mixed {k}")
        for k in ("source", "instructions", "slots"):
            require(len({cases[f"{depth}/{v}"][k] for v in VARIANTS if v != "manual_sv"})
                    == 1, f"unexpected {k} change")
        require(cases[f"{depth}/manual_sv"]["source"] != cases[f"{depth}/default_sv"]["source"],
                "manual source must differ")
    return result
