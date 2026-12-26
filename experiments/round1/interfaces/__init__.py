"""F01 experiment. The order of the two endpoints assigns their roles."""
from dataclasses import dataclass
import re


@dataclass(frozen=True)
class Pin:
    name: str
    direction: str
    kind: str
    at: str

    def describe(self):
        return f"{self.name} ({self.at}) {self.direction} {self.kind}"


def load_ports(path, instance):
    """Only flat non-parametric signatures in these fixtures. Reject unknown syntax."""
    text = path.read_text()
    start = text.index("(", text.index("module ")) + 1
    end = text.index(")", start)
    pins = {}
    for part in text[start:end].split(","):
        match = re.fullmatch(r"\s*(in|out)\s+(\w+):\s*(bit|clock|uint\[\d+\])\s*", part)
        if not match:
            raise ValueError(f"unsupported port in {path.name}: {part!r}")
        direction, name, kind = match.groups()
        i = start + match.start(2)
        line = text.count("\n", 0, i) + 1
        col = i - text.rfind("\n", 0, i)
        if name in pins:
            raise ValueError(f"duplicate {instance}.{name}")
        pins[name] = Pin(f"{instance}.{name}", direction, kind, f"{path.name}:{line}:{col}")
        start += len(part) + 1
    return pins


def connect(forward, reverse, left, right, overrides=()):
    """Check the original pins before an explicit driver override. Return (driver, load)."""
    if not (forward or reverse) or forward.keys() & reverse.keys():
        raise ValueError("shape requires at least one field and disjoint directions")
    fields = forward | reverse
    changes = {}
    for key, driver in overrides:
        if key not in fields or key in changes:
            raise ValueError(f"unknown or repeated override {key}")
        changes[key] = driver
    links = {}
    for key, kind in fields.items():
        src, dst = (left, right) if key in forward else (right, left)
        a, b = src.get(key), dst.get(key)
        if a is None or b is None:
            def endpoint(pins, pin):
                if pin:
                    return pin.describe()
                example = next(iter(pins.values()), None)
                scope = example.name.rsplit(".", 1)[0] if example else "?"
                return f"missing {scope}.{key}"

            detail = endpoint(src, a), endpoint(dst, b)
            raise ValueError(f"{key}: expected out {kind} -> in {kind}, got {' -> '.join(detail)}")
        if (a.direction, a.kind, b.direction, b.kind) != ("out", kind, "in", kind):
            raise ValueError(f"{key}: expected out {kind} -> in {kind}, "
                             f"got {a.describe()} -> {b.describe()}")
        driver = changes.get(key, a)
        if (driver.direction, driver.kind) != ("out", kind):
            raise ValueError(f"{key}: expected out {kind}, got {driver.describe()} -> {b.describe()}")
        links[key] = driver, b
    loads = [load.name for _, load in links.values()]
    if len(loads) != len(set(loads)):
        raise ValueError("duplicate physical destination")
    return links
