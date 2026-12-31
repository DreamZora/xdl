"""An explicit output selection for the stage 39b RAM project."""
from dataclasses import dataclass
from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path

from xumi_tools.project import encoded

from ..stage39b.shared import VARIANTS, design, require, word
from ..stage39cost import config
from ..stage42paths import expected

HERE = Path(__file__).resolve().parent
EVIDENCE = HERE.parent / "stage42paths" / "results.json"
DEPTHS = (8, 256)
IMAGES = ("original", "edited")
TARGETS = ("hx1k", "ecp5", "ecp5_nobram")


@dataclass(frozen=True)
class Choice:
    depth: int
    variant: str
    image: str
    target: str

    def __post_init__(self):
        require(self.depth in DEPTHS and self.variant in VARIANTS and
                self.image in IMAGES and self.target in TARGETS, f"unsupported choice {self}")

    @property
    def name(self):
        return f"{self.depth}/{self.variant}/{self.image}/{self.target}"

    @property
    def emit(self):
        return config(self.variant)[1]


def hexdigest(data):
    return sha256(data).hexdigest()


@lru_cache(maxsize=4)
def stimulus(depth, image):
    """Compute complete rows once, including before/after and the simulator verdict."""
    checks, pins = expected(depth, image)
    stimuli, rows = [], []
    for index, line in enumerate(checks.splitlines(), 1):
        sample = json.loads(line)
        stimuli.append(" ".join(f"{x:x}" for x in sample["inputs"].values()) + "\n")
        rows.append(dict(sample=index, before=sample.get("before"), after=sample["expect"]))
    count = len(rows)
    require(count == 6*depth+4, "incomplete stimulus")
    end = dict(status="ok", engine="interpreter", samples=count, checked=count)
    trace = dict(**end, sha256=hexdigest(encoded(rows + [end])))
    return (checks.encode(), trace, hexdigest(pins.encode()), hexdigest("".join(stimuli).encode()))


def inputs(choice):
    source = design(choice.depth, choice.variant == "manual_sv").encode()
    words = [word(i) for i in range(choice.depth)]
    if choice.image == "edited":
        words[0] = 0
    image = "".join(f"{w:04x}\n" for w in words).encode()
    checks, trace, pin_hash, stimulus_hash = stimulus(choice.depth, choice.image)
    files = {"Ram.xum": source, "data.hex": image, "checks.jsonl": checks}
    identity = dict(source_sha256=hexdigest(source), image_sha256=hexdigest(image),
                    stimulus_sha256=stimulus_hash, trace_sha256=pin_hash, cycles=trace["samples"])
    return files, trace, identity
