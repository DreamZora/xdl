"""Keep one lane observable and let synthesis eliminate the other four."""
import json
import re
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.holdout import submitted
from experiments.stage13.hardware import logic
from experiments.stage7a.runner import invoke, success
from experiments.syntax.verify_rtl import run
from .check import HERE
from .oracle import contracts


def cones(exe, lib, official, arm, upgraded):
    folder = submitted(HERE / 'submissions') / arm / '1' if upgraded else HERE / arm
    text = (folder / 'desk.xum').read_text()
    cmd = [exe, 'desk.xum']
    if arm == 'typed':
        if official:
            text = text.replace('import trial.queue', 'import std.stream as queue')
        cmd += ['--library-root', lib]
    costs = {}
    for lane in contracts(3):
        def prune(match):
            if match['lane'] == lane:
                return match[0]
            return match['pin'] + '0'

        pruned = re.sub(r'(?P<pin>drive \w+_(?P<lane>\w) = ).*', prune, text)
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'desk.xum').write_text(pruned)
            (root / 'dut.sv').write_text(success(invoke(root, cmd, '--emit', 'sv')))
            run(root, 'yosys', '-qp', 'read_verilog -sv dut.sv; synth -top desk -flatten -noabc; '
                'check -assert; scc -expect 0; write_json mapped.json')
            costs[lane] = logic(json.loads((root / 'mapped.json').read_bytes())['modules']['desk'])
    return costs
