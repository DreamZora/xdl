"""Compare candidate system reports with the frozen stage-102 observations."""
import json
from pathlib import Path
import sys

BASE = Path("docs/measurements/stage-102")


def read(path):
    return json.loads(path.read_bytes())


def compare(work):
    for filename, reference in (
        ("soc", "soc/results"), ("small", "tensor/small"),
        ("hardware", "tensor/hardware"), ("n5", "tensor/n5")
    ):
        if (work / f"{filename}.json").read_bytes() != (BASE / f"{reference}.json").read_bytes():
            raise ValueError(f"{filename}: compare against {BASE}/{reference}.json")

    # The separate F22 run exports hardware, but does not rerun mapped replay.
    reboot = read(work / "reset.json")
    original = read(BASE / "soc/reset.json")
    for field in ("projects", "cases", "faults", "exports"):
        if reboot[field] != original[field]:
            raise ValueError(f"reset: {field} changed")

    stream = read(work / "stream.json")
    baseline = read(BASE / "stream/results.json")
    observed = {}
    for case in ("small", "large"):
        varying = ("samples_kib", "replay_with_checker_s")
        observed[case] = {key: stream[case]["long"].pop(key) for key in varying}
        for key in varying:
            del baseline[case]["long"][key]
    if stream != baseline:
        raise ValueError("stream: unexpected difference outside memory samples and elapsed time")
    return observed


if __name__ == "__main__":
    print(json.dumps(compare(Path(sys.argv[1])), indent=2))
