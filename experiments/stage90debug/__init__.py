"""Follow an edit in Capture through LSP, V1, netmap and an RTL waveform."""
from pathlib import Path
import shutil

from ..stage86projects import WORKSPACE

HERE = Path(__file__).resolve().parent
TOP = "Capture.xum"
PACK = "Pack.xum"
MEASURE = "measure/Measure.xum"


def fixture(root, *, workspace=WORKSPACE, manifest_name="xumi.toml", top_name=TOP, pack=PACK):
    """Move the existing record concatenation into an editable, root-local module."""
    shutil.copytree(workspace, root, dirs_exist_ok=True)
    manifest = root / manifest_name
    manifest.write_text(manifest.read_text().replace("[dependencies]", f'libs = ["{pack}"]\n\n[dependencies]'))
    top = root / top_name
    top.write_text(top.read_text().replace(
        "let word = cat(number, cat(profile, sample))",
        "inst packet = Pack(number = number, profile = profile, sample = sample)"
    ).replace("data_in = word", "data_in = packet.word"))
    (root / pack).write_text("""module Pack(in number: uint[8], in profile: uint[2], in sample: uint[8], out word: uint[18]) {
    drive word = cat(number, cat(profile, sample))
}
""")
