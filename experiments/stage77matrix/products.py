"""Exhaustively check the substitute multiplier and the original full product."""
import json
import subprocess
from hashlib import sha256
from pathlib import Path


def compare(default, legacy):
    inputs = b"".join(
        (f'{{"inputs":{{"a":{a},"b":{b}}},"expect":{{"value":{a*b}}}}}\n').encode()
        for a in range(256) for b in range(256)
    )
    traces = []
    sources = {}
    for exe, source in [(default, "examples/stage54bind/local/Multiply.xdl"),
                        (legacy, "tests/fixtures/Multiply.xdl")]:
        sources[source] = sha256(Path(source).read_bytes()).hexdigest()
        output = subprocess.check_output(
            [exe, source, "--sim", "-", "--batch-size", "256"], input=inputs, timeout=90)
        rows = output.splitlines()
        if json.loads(rows.pop()) != dict(samples=65536, checked=65536, engine="interpreter", status="ok"):
            raise ValueError(f"incomplete product run {exe}")
        for i, row in zip(range(65536), rows, strict=True):
            if json.loads(row) != dict(sample=i+1, before=None, after=dict(value=(i//256)*(i%256))):
                raise ValueError(f"{exe}: wrong product at {i//256} * {i%256}")
        traces.append(sha256(output).hexdigest())
    if traces[0] != traces[1]:
        raise ValueError("different product traces")
    return dict(samples=65536, sources=sources, inputs=sha256(inputs).hexdigest(), trace=traces[0])
