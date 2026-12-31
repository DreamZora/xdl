"""N4b shared memory system, from CPU reset to the final ROM and RAM scans."""
from dataclasses import dataclass
from itertools import zip_longest
import json
from pathlib import Path
from types import SimpleNamespace

from ..axi_lite.live import _finish, replay
from ..stage6a.oracle import vectors_text
from . import board, control, firmware
from .generate import OUTPUTS, materialize

DEFAULT = Path(__file__).resolve().parents[2] / "target/release/xumi"


@dataclass
class Case:
    profile: str
    ports: SimpleNamespace
    graph: dict
    args: list
    samples: int

    @property
    def rows(self):
        return self.ports.vectors


def live(work, command, profile):
    def exchange(process, engine):
        rows = []
        def tick(**changes):
            pins = dict(rst=0, inject=int(profile.endswith("_retry")), scan=0, scan_addr=0) | changes
            process.stdin.write(json.dumps(dict(inputs=pins))+"\n")
            process.stdin.flush()
            line = process.stdout.readline()
            if not line:
                raise ValueError(f"sample {len(rows)+1}: {process.stderr.read(500)}")
            sample = json.loads(line)
            if sample["sample"] != len(rows)+1:
                raise ValueError("sample out of order")
            rows.append((pins, sample["after"], sample["before"]))
            return sample["before"]

        tick(rst=1)
        for _ in range(60000):
            before = tick()
            if before["trap"] and not before["interrupt"]:
                raise ValueError(f"sample {len(rows)}: synchronous exception at {before['pc']:#x}")
            if before["retire"] and before["wmask"] and before["mem_addr"] == firmware.EXIT:
                if before["pc"] != firmware.FINISH or before["mem_data"] != 1:
                    raise ValueError(f"sample {len(rows)}: firmware failure {before['mem_data']}")
                break
        else:
            raise ValueError(f"{profile}: execution timeout")
        for index in range(control.SIZE//4):
            tick(rst=1, scan=1, scan_addr=index)
        _finish(process, engine, len(rows))
        return rows

    return replay(work, command, "interpreter", exchange)


def compare(rows, profile):
    """Fail on the first differing sample, including length and idle payloads."""
    for n, (actual, expected) in enumerate(zip_longest(rows, board.trace(profile)), 1):
        if actual is None or expected is None:
            raise ValueError(f"sample {n}: length mismatch")
        for stage, got, want in zip(("inputs", "before", "after"), (actual[0], actual[2], actual[1]),
                                    (expected[0], expected[2], expected[1]), strict=True):
            if want is None:
                if got is not None:
                    raise ValueError(f"sample {n} {stage}: expected unobserved initial state")
                continue
            if (stage != "inputs" and want.keys() != OUTPUTS.keys()) or (
                    got is None or got.keys() != want.keys()):
                raise ValueError(f"sample {n} {stage}: unexpected pin set")
            for key, value in want.items():
                if type(got[key]) is not int or got[key] != value:
                    raise ValueError(f"sample {n} {stage} {key}: expected {value}, got {got[key]}")


def prepare(work, profile, *, rebuild=False, compiler=DEFAULT):
    ports, graph, args = materialize(work, profile, rebuild=rebuild)
    if compiler is None:
        ports.vectors = [(pins, dict(sorted(post.items())), dict(sorted(pre.items())) if pre else None)
                         for pins, post, pre in board.trace(profile)]
    else:
        ports.vectors = live(work, [Path(compiler).resolve(), *args], profile)
        compare(ports.vectors, profile)
    (work/"vectors.jsonl").write_text(vectors_text(ports))
    return Case(profile, ports, graph, args, len(ports.vectors)-control.SIZE//4)
