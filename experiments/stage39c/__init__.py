"""Stage 39c application-level consumers of write-through read ports."""
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent


@dataclass(frozen=True)
class Design:
    top: str
    leaf: str
    inputs: dict
    outputs: dict
    data: str
    sink: str


QUERY = Design("LatestQuery", "Samples",
               dict(rst=1, update=1, slot=8, lanes=2, reading=16, query=1, key=8, take=1),
               dict(ready=1, valid=1, tag=8, reply=16, checksum=16), "reading", "checksum")
VOICE = Design("SynthVoice", "WaveTable",
               dict(rst=1, tick=1, increment=12, offset=8, attenuate=1, patch=1, point=8, level=8),
               dict(strobe=1, dac=8), "level", "dac")
DESIGNS = (QUERY, VOICE)


def require(ok, reason):
    if not ok:
        raise ValueError(reason)
