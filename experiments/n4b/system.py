"""N4b shared memory system, from CPU reset to the final ROM and RAM scans."""
from dataclasses import dataclass
import json
from pathlib import Path
from types import SimpleNamespace

from ..axi_lite.live import _finish, replay
from ..stage6a.oracle import vectors_text
from . import control, firmware
from .generate import materialize

DEFAULT = Path(__file__).resolve().parents[2] / "target/release/xdl"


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


def prepare(work, profile, *, rebuild=False, compiler=DEFAULT):
    ports, graph, args = materialize(work, profile, rebuild=rebuild)
    ports.vectors = live(work, [Path(compiler).resolve(), *args], profile)
    (work/"vectors.jsonl").write_text(vectors_text(ports))
    return Case(profile, ports, graph, args, len(ports.vectors)-control.SIZE//4)
