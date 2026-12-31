"""Distinguish an out-of-range latency from a legal but mismatched caller setting."""
import argparse
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from ..stage40a import source
from . import HERE, require


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    exe = parser.parse_args().compiler.resolve(strict=True)
    with TemporaryDirectory() as folder:
        core = Path(folder)/"Probe.xum"
        core.write_text(source())
        cmd = [exe, HERE/"Dispatch.xum", "--lib", core, "--events", HERE/"short.jsonl"]
        output = subprocess.check_output(cmd, text=True, timeout=30)
        summary = json.loads(output.splitlines()[-1])
        require(summary == dict(status="ok", events=22, checked=22, engine="interpreter"), summary)
        print(summary)
        # Same top-level pins and clock. Only the caller latency changes.
        for lag, diagnostic in ((1, "E_CONSTRAINT: L >= 2 failed"),
                                (3, "E_MISMATCH: event 8 signal=present expected=1 actual=0")):
            result = subprocess.run([*cmd, "-P", f"L={lag}"], text=True, capture_output=True, timeout=30)
            require(result.returncode == 1 and diagnostic in result.stderr, result.stderr)
            print(f"L={lag}", diagnostic)


if __name__ == "__main__":
    main()
