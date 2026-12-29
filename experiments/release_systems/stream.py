"""Check a continuous backpressured raster, a late bad sample and an in-session repair."""
import argparse
from collections import deque
from hashlib import sha256
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory

from ..conv.edits.session import session
from ..stage7d.check_session import request
from ..stage7d.long_session import encode
from ..stage7d.measure import digest
from ..stage8b.simulation.trace import project
from ..stage72 import require
from ..video import H, PORTS, SOURCES, W
from ..video.oracle import Stream, convolve

FRAMES = 2048
SEED = 106428


def vectors(path, frames=FRAMES):
    """Drive valid until accepted. Check real output handshakes against whole-frame convolution."""
    rng, stream, pending = Random(SEED), Stream(), deque()
    counts = dict(samples=0, accepted=0, outputs=0, frames=0, blocked=0, stalls=0, tail_stalls=0)
    fault = None

    def beat(out, pixel=None, ready=1, rst=0):
        nonlocal fault
        stream.edge(pixel, ready, rst)
        stream.rows = stream.rows[-1:]
        row = stream.rows[0]
        counts["samples"] += 1
        item = dict(inputs=row["inputs"], expect=project(row["after"], PORTS[1]))
        if not rst:
            pre = item["before"] = project(row["before"], PORTS[1])
            if pixel is not None:
                counts["accepted" if pre["ready_in"] else "blocked"] += 1
            if pre["valid_out"]:
                require(pending and all(pre[k] == v for k, v in pending[0].items()), "changed pixel order")
                if ready:
                    pending.popleft()
                    counts["outputs"] += 1
                    counts["frames"] += pre["last_out"]
                    if pre["last_out"] and counts["frames"] == frames-1:
                        value = pre["strength"]
                        fault = dict(index=counts["samples"], kind="sample", signal="strength", phase="before",
                                     inputs=row["inputs"], expected=value ^ 1, actual=value)
                else:
                    counts["stalls"] += 1
                    counts["tail_stalls"] += pre["last_out"]
        print(encode(item), file=out)

    with path.open("x") as out:
        beat(out, rst=1)
        for _ in range(frames):
            frame = [rng.randrange(256) for _ in range(W*H)]
            pending.extend(convolve(frame, x, y) for y in range(H-2) for x in range(W-2))
            for pixel in frame:
                if rng.randrange(5) == 0:
                    beat(out, ready=rng.randrange(2))
                beat(out, pixel, rng.randrange(2))
                while stream.held is not None:
                    beat(out, pixel, rng.randrange(2))
        beat(out)
        beat(out)
        require(not stream.frame and not pending and not stream.rows[0]["after"]["valid_out"]["value"],
                "undrained pipeline")
    require(fault and counts["accepted"] == frames*W*H and counts["frames"] == frames
            and counts["outputs"] == frames*(W-2)*(H-2), "incorrect delivery count")
    return dict(seed=SEED, **counts, fault=fault, vectors=digest(path))


def replay(binary, work, frames=FRAMES):
    from json import loads
    from ..stage72scale.replay import compare

    files = [Path(p) for p in SOURCES]
    for source in files:
        (work/source.name).write_bytes(source.read_bytes())
    exe = digest(binary)
    correct = work/"correct.jsonl"
    report = vectors(correct, frames)
    fault = report["fault"]
    bad = work/"wrong.jsonl"
    with correct.open() as src, bad.open("x") as out:
        for i, line in enumerate(src, 1):
            if i == fault["index"]:
                item = loads(line)
                item["before"]["strength"] ^= 1
                line = encode(item)+"\n"
            out.write(line)
    msg = dict(version=1, top=files[0].name, libs=[p.name for p in files[1:]])
    hashes = {}
    with session(work, binary, errors=True) as process:
        for key, path in (("initial", correct), ("bad", bad), ("repair", correct)):
            answer = request(process, dict(msg, sim=path.name))
            trace = answer["trace"]
            if key == "bad":
                diagnostic = answer["diagnostic"]
                require(answer["ok"] is False and diagnostic["code"] == "E_MISMATCH"
                        and encode(diagnostic["event"]) == encode(fault) and "artifacts" not in answer
                        and len(trace) == fault["index"]-1, "wrong late first error")
                require(sha256(encode(trace).encode()).hexdigest() == hashes["prefix"], "changed prefix")
            else:
                require(answer["ok"] is True and answer["plan_reused"] is (key == "repair"), "wrong plan")
                with correct.open() as lines:
                    require(compare(iter(trace), lines, "sim") == report["samples"], "short raster")
                hashes[key] = sha256(encode(trace).encode()).hexdigest()
                if key == "initial":
                    hashes["prefix"] = sha256(encode(trace[:fault["index"]-1]).encode()).hexdigest()
            del answer, trace
    require(hashes["initial"] == hashes["repair"] and exe == digest(binary), "unstable recovery")
    return dict(compiler=exe, sources={p.name: digest(p) for p in files}, **report, traces=hashes)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, required=True)
    options = cli.parse_args()
    with TemporaryDirectory() as scratch:
        print(encode(replay(options.compiler.resolve(strict=True), Path(scratch))))
