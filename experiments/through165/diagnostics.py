"""Re-evaluate frozen edits, never replacing a recorded answer or its score."""
from argparse import ArgumentParser
from collections import Counter
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from experiments.holdout import submitted
from experiments.stage165.judge import inputs
from experiments.stage165.packets import HERE
from experiments.stage165.trial import design
from experiments.stage72 import require


def check(exe, archive, queries, failures):
    topics = Counter()
    errors = Counter()
    for line in (archive/'attempts.jsonl').read_text().splitlines():
        row = json.loads(line)
        for event in row['events']:
            if event['action'] == 'explain':
                topics[event['topic']] += 1
            if event['action'] != 'submit' or event['independent']['compiled']:
                continue
            original = event['detail']
            if original.startswith('{'):
                diagnostic = json.loads(original)
                original = diagnostic['code'] + ': ' + diagnostic['message']
            code, hint = next((code, hint) for code, issue, hint in [
                ('E_CALL', 'concat/2', 'cat(high, low)'),
                ('E_RANGE', 'invalid slice', 'slice(word, high, low)'),
                ('E_TYPE', 'two untyped operands', 'static if'),
                ('E_NAME', 'permit[0]', 'bit_at(permit, index)'),
                ('E_TYPE', 'unpack requires', 'Flags(word)'),
                ('E_SYNTAX', 'expected an expression, got >', 'shr(word, amount)'),
            ] if code in original and issue in original)
            saved = archive/row['id']/str(event['number'])
            with TemporaryDirectory() as folder:
                work = Path(folder)
                spec = inputs(row['domain'], row['task'], saved, work)
                command = [exe, *design(spec, work), '--emit', 'signature']
                r = subprocess.run(command, cwd=work, capture_output=True, text=True, timeout=30)
                require(r.returncode and code in r.stderr and hint in r.stderr, (saved, r.stderr))
            errors[hint] += 1
    for term in topics:
        r = subprocess.run([exe, 'explain', term], check=True, capture_output=True, timeout=15)
        require(b'module ' in r.stdout or term == '--help', term)
    require(sum(topics.values()) == queries and sum(errors.values()) == failures, (topics, errors))
    print(json.dumps(dict(archive=archive.name, requests=topics, hints=errors), sort_keys=True))


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('compiler', type=Path)
    program = parser.parse_args().compiler.resolve(strict=True)
    check(program, submitted(HERE/'answers'), 110, 18)
    check(program, submitted(HERE/'feedback/original'), 43, 6)
    check(program, submitted(HERE/'feedback/revised'), 19, 0)
