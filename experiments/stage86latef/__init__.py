"""Compare deferred and eager transfers with the RC2 cold-build oracle."""
import gzip
from pathlib import Path

from xumi_tools.coverage import decode, require
from xumi_tools.project import digest
from .. import stage86rollback as old
from ..stage86edges import fingerprint
from ..stage86edges.__main__ import compilers
from ..stage86edits import sha
from ..stage86first import PATCH
from .cases import edits, verify_pair

ARCHIVE = Path(__file__).with_name("late.json.gz")
# Ordered inputs and hot/cold frame digests measured with the RC2 static executable.
REFERENCE = "46db6e250a5450659489fe693c8746d6ce8255dc33f423099a644d4d327a7055"
PROBE_SOURCES = dict(rc2="5af8399c5403f8540a6a98c80bf89fa3020c7555d01ff42c4df7d2aa1acf803f",
                     bounded="8a88e68237569bb537e92e198a062627e38470d31e28cc488d4865946ce00cc7",
                     first="39f12a060b8ba4eb62d9ecbe4f830116881d881f1b02a479bb53bfb95622495b")


def identity(inputs):
    versions = compilers(PATCH)
    expected = dict(rc2=versions["rc2"], first=versions["candidate"], bounded=compilers(old.PATCH)["candidate"])
    require(inputs["static"] == expected and inputs["patch"] == digest(PATCH), "wrong static build")
    require({k: fingerprint(v) for k, v in inputs["sources"].items()} == PROBE_SOURCES, "wrong probe source")
    probes = inputs["probes"]
    require(probes.keys() == expected.keys() and len(set((*probes.values(), *expected.values()))) == 6
            and all(len(v) == 64 and len(bytes.fromhex(v)) == 32 for v in probes.values()), "wrong probe")


def verify(data):
    identity(data["inputs"])
    baseline = decode(gzip.decompress(old.ARCHIVE.read_bytes()))
    old.verify(baseline)
    for row, reference in zip(data["rollback"], baseline["rows"], strict=True):
        want = {k: reference[k] for k in ("name", "inputs", "hot", "cold")}
        want.update(rc2=reference["original"], first=reference["bounded"])
        require(row == want, ("changed 86d recovery", row["name"]))
    require(data["locks"] == dict(rc2=baseline["locks"]["rc2"], first=baseline["locks"]["candidate"]),
            "lock publication changed")

    replies = data["replies"]
    require(all(s.endswith("\n") and s.count("\n") == 1 and sha(s.encode()) == key
                for key, s in replies.items()), "frame digest mismatch")
    frames, used = [], set()
    for step, row in zip(edits(), data["rows"], strict=True):
        require(row["name"] == step.name and row["inputs"] == fingerprint([step.request, step.files]),
                ("wrong inputs", step.name))
        verify_pair(step, row, decode(replies[row["hot"]]), decode(replies[row["cold"]]))
        frames.append([row[k] for k in ("name", "inputs", "hot", "cold")])
        used.update((row["hot"], row["cold"]))
    require(used == replies.keys() and fingerprint(frames) == REFERENCE, "changed RC2 replies")
