"""Serialize the shared stimulus and both observations without losing wide values."""
import json

from experiments.stage94.spec import IDS, cases, ports


def words(values):
    # JSON floating-point numbers would round the 112-bit matrix.
    return {name: str(value) for name, value in values.items()}


def vectors(key):
    inputs, outputs = ports(key)
    clocks = [k for k in inputs if k in ("clk", "clk_src", "clk_dst")]
    rows = []
    for values, before, after in cases(key):
        rows.append({
            "drive": words({k: values[k] for k in inputs if k not in clocks}),
            "edges": {k: values.get(k, 1) for k in clocks},
            "pre": None if before is None else words(before),
            "post": words(after),
        })
    return {"id": key, "inputs": inputs, "outputs": outputs, "clocks": clocks, "rows": rows}


if __name__ == "__main__":
    print(json.dumps([vectors(key) for key in IDS]))
