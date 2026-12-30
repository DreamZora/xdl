"""Keep the shift distance's high bits when its width exceeds a host word."""
import argparse
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.stage141events.__main__ import sandbox
from experiments.stage141hold.__main__ import compare, encode, run, trace

from .arithmetic import lane


def verify(compiler):
    with TemporaryDirectory() as root:
        work = Path(root)
        original = Path(__file__).with_name("lane.xdl").read_text()
        (work / "lane.xdl").write_text(original.replace("distance: uint[13]", "distance: uint[W]"))
        cmd = sandbox(compiler, work)
        for w in (129, 512, 8193):
            samples = []
            for row in lane(w)[2][:10]:
                high = 1 << (w - 1)
                pins = row["inputs"]
                inputs = dict(pins, distance=high | pins["distance"])
                expected = dict(row["expect"], left=0, right=0,
                                sign_fill=(1 << w) - 1 if pins["a"] & high else 0)
                samples.append(dict(inputs=inputs, expect=expected))
            for engine in ("interpreter", "orc"):
                for mode in ("sim", "events"):
                    command = [*cmd, "lane.xdl", "-P", f"W={w}", "--engine", engine, "--" + mode, "-"]
                    got = run(work, command, encode(samples))
                    compare(got, trace(samples, mode, engine))
                    print(w, engine, mode, got[-1]["checked"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    verify(parser.parse_args().compiler.resolve(strict=True))
