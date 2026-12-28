"""Check both diagnostic windows without changing the earlier 74 screen."""
from statistics import median

from ..stage72 import encode, require
from ..stage74 import digest, order
from ..stage74edits.report import summarize
from . import HERE, read


def counter(data, cpu, info, tools):
    require((data["cpu"], data["tools"], data["input"]) == (cpu, tools, info), "counter identity")
    rows = data["samples"]
    require([(i, k) for i, k, _, _ in rows] == [(i, k) for i in range(1, 13) for k in order(0, i)]
            and all(type(v) is int and v > 0 for _, _, t, m in rows for v in (t, m)),
            "missing or invalid counter measurement")
    times = {k: [t for _, j, t, _ in rows if j == k] for k in ("base", "test", "repeat")}

    def delta(key):
        return [(b/a-1)*100 for a, b in zip(times["base"], times[key], strict=True)]

    return dict(median_ns={k: median(v) for k, v in times.items()},
                change_pct=round(median(delta("test")), 3),
                noise_pct=round(median(map(abs, delta("repeat"))), 3))


def audit(root):
    earlier = read(HERE/"rc2/runs/runs.json.gz")
    replies = read(HERE/"rc2/paired/samples.json.gz")["replies"]
    tools = {k: v["compiler"] for k, v in earlier["tools"].items()}
    results = {}
    for cpu in (10, 12):
        sub = root/str(cpu)
        item = dict(counter=counter(read(sub/"counter.json.gz"), cpu, earlier["cases"]["counter"]["input"], tools))
        for label, key in (("paired", "test"), ("repeat", "base")):
            raw = read(sub/label/"samples.json.gz")
            data = summarize(raw)
            require(data["complete"] and data["host"]["cpu"] == cpu and raw["replies"] == replies and
                    data["compilers"] == dict(reference=tools["base"], candidate=tools[key]), "wrong edit pair")
            item[label] = data["cases"]["first.fresh"]["response_ns"]
        item["reports"] = {str(p.relative_to(sub)): digest(p) for p in sub.rglob("*.json.gz")}
        results[str(cpu)] = item
    return results


if __name__ == "__main__":
    print(encode(audit(HERE/"diagnostics")).decode(), end="")
