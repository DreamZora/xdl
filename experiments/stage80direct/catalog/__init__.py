"""Exercise both exported clients on the same explicitly selected library root."""
import json
from pathlib import Path

from experiments.holdout import original

HERE = original(Path(__file__).resolve().parents[1]) / "catalog"
LIBS = ("native", "std")


def vectors():
    for words in range(64):
        for address in range(4):
            valid = int(address < 3)
            yield dict(inputs=dict(addr=address, words=words),
                       expect=dict(data=(words >> (2*address)) & 3, hot=valid << address,
                                   selected=valid, decoded=valid))


def project(folder, key):
    folder.mkdir()
    (folder/"Duo.xdl").write_text((HERE/"Duo.xdl").read_text().replace("native.coding", key+".coding"))
    (folder/"steps.jsonl").write_text("".join(json.dumps(row)+"\n" for row in vectors()))
    (folder/"xdl.toml").write_text('version=1\ntop="Duo"\nsource="Duo.xdl"\n'
                                   'library_roots=["stdlib"]\n[tests]\nsuite="steps.jsonl"\n')
    return folder/"xdl.toml"
