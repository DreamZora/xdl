"""Post-submission comparison of the indicator and gating structures."""

from experiments.holdout import submitted
from argparse import ArgumentParser
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.constant_math.hold.hardware import FORMATS, hardware
from experiments.stage39c import require

from .__main__ import HERE, materialize, reference, trace


def controls(exe):
    case = reference(True)
    with TemporaryDirectory() as tmp:
        work = Path(tmp)/'test'
        materialize(submitted(HERE / "answers")/'source'/'1'/'energy.toml', work)
        path = work/'energy.xum'
        original = path.read_text()
        rd = ('(read_capture | (read_scale | read_fault))',
              '(at_capture ? hw_capture : (at_scale ? r_scale : read_fault))')
        scale = [('let mask_scale = slice(strobes, 31, 0)',
                  'let mask_scale = complete & wr & at_scale ? strobes : 0'),
                 ('complete & wr & at_scale ? ((r_scale & (mask_scale ^ 4294967295)) | data_scale) : r_scale',
                  '(r_scale & (mask_scale ^ 4294967295)) | data_scale')]
        fault = [('let data_fault = slice(wdata, 31, 0) & mask_fault',
                  'let data_fault = complete & wr & at_fault ? (strobes & wdata) : 0'),
                 ('(complete & wr & at_fault ? (r_fault & (data_fault ^ 4294967295)) : r_fault)',
                  '(r_fault & (data_fault ^ 4294967295))')]
        out = {}
        for name, changes in [('rd', [rd]), ('scale', scale), ('fault', fault),
                              ('together', [rd] + scale + fault)]:
            text = original
            for old, new in changes:
                require(text.count(old) == 1, old)
                text = text.replace(old, new)
            path.write_text(text)
            require(trace(exe, work, case) is None, name)
            out[name] = {fmt: hardware(work, [exe, path], case, fmt)[1] for fmt in FORMATS}
    return out


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('compiler', type=Path)
    print(json.dumps(controls(parser.parse_args().compiler.resolve(strict=True)), indent=2, sort_keys=True))
