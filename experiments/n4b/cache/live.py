"""Observe the full Xumi board without driving any internal response."""
import json

from ...axi_lite.live import _finish, replay
from .. import firmware
from ..control import SIZE


def run(work, command, profile, exit_code):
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
                raise ValueError("unexpected sample number")
            rows.append((pins, sample["after"], sample["before"]))
            return sample["before"]

        tick(rst=1)
        for _ in range(60000):
            b = tick()
            if b["trap"] and not b["interrupt"]:
                raise ValueError(f"sample {len(rows)}: synchronous trap")
            if b["retire"] and b["wmask"] and b["mem_addr"] == firmware.EXIT:
                if (b["pc"], b["mem_data"]) != (firmware.FINISH, exit_code):
                    raise ValueError(f"unexpected exit at sample {len(rows)}: {b['mem_data']}")
                break
        else:
            raise ValueError("firmware did not terminate")
        for i in range(SIZE//4):
            tick(rst=1, scan=1, scan_addr=i)
        _finish(process, engine, len(rows))
        return rows

    return replay(work, command, "interpreter", exchange)
