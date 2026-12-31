"""Check all 16-bit write masks and read disable after a same-address collision."""
import argparse
import json
from pathlib import Path
import random
import subprocess
from tempfile import TemporaryDirectory


HERE = Path(__file__).resolve().parent


def vectors(work, width, depth):
    rng = random.Random(36)
    full = (1 << width) - 1
    addresses = 1 << max(1, (depth - 1).bit_length())
    words = (HERE.parent / "data.hex").read_text() if width == 16 else "".join(
        f"{rng.getrandbits(width):x}\n" for _ in range(depth))
    (work / "data.hex").write_text(words)
    cells = [int(line, 16) for line in words.splitlines()]
    q = None
    count = 0

    def tick(rst, re, ra, we, wa, data, mask):
        nonlocal count, q
        row = dict(inputs=dict(rst=rst, re=re, raddr=ra, we=we, waddr=wa, wdata=data, mask=mask))
        if q is not None:
            row["before"] = dict(q=q)
        if rst:
            q = 0
        else:
            # The reference commits each enabled bit before a possible read.
            if we and wa < depth:
                for i in range(width):
                    bit = 1 << i
                    if mask & bit:
                        cells[wa] = (cells[wa] & ~bit) | (data & bit)
            if re:
                q = cells[ra] if ra < depth else 0
        row["expect"] = dict(q=q)
        stream.write(json.dumps(row, separators=(",", ":")) + "\n")
        count += 1

    def scan():
        tick(1, 1, 0, 1, 0, full, full)
        for addr in range(addresses):
            tick(0, 1, addr, 0, 0, 0, 0)

    with (work / "vectors.jsonl").open("w") as stream:
        scan()
        if width == 16:
            for mask in range(1 << width):
                a = mask % depth
                tick(0, 1, a, 1, a, cells[a] ^ full, mask)
                tick(0, 0, a, 1, a, cells[a] ^ full, full)
        for i in range(4096):
            a = rng.randrange(addresses)
            tick(int(i % 101 == 100), rng.getrandbits(1), a, rng.getrandbits(1),
                 rng.randrange(addresses) if i % 2 else a, rng.getrandbits(width), rng.getrandbits(width))
        scan()
    return count


def check(work, compiler):
    old = (HERE.parent / "Ram.xum").read_text()
    if old.count("read_old(") != 1:
        raise ValueError("expected exactly one read port")
    (work / "native.xum").write_text(old.replace("read_old(", "read_new("))
    candidate = (HERE / "Ram.xum").read_text()
    (work / "Ram.xum").write_text(candidate)
    (work / "fault.xum").write_text(candidate.replace("re ? (hit ? mask : 0) : forwarded", "hit ? mask : 0"))
    for width, depth in [(16, 256), (1, 1), (8, 3), (65, 5)]:
        n = vectors(work, width, depth)
        args = ["-P", f"W={width}", "-P", f"D={depth}", "--image", "DATA=data.hex",
                "--sim", "vectors.jsonl", "--batch-size", "256"]
        for source in ("native.xum", "Ram.xum"):
            log = subprocess.check_output([compiler, source, *args], cwd=work, timeout=60)
            if json.loads(log.splitlines()[-1]) != dict(status="ok", checked=n, samples=n, engine="interpreter"):
                raise ValueError(f"incomplete replay of {source}")
        print(f"W={width} D={depth} checked={n} per version")
        if width == 16:
            job = subprocess.run([compiler, "fault.xum", *args], cwd=work, timeout=60, capture_output=True)
            if job.returncode != 1 or b"E_MISMATCH: sample 259 phase=after signal=q " not in job.stderr:
                raise ValueError(f"unexpected read-disable result: {job.stderr[:300]}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    with TemporaryDirectory() as tmp:
        check(Path(tmp), parser.parse_args().compiler.resolve(strict=True))
