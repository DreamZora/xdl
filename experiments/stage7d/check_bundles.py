"""Exercise capture after real edits, separately from latency measurements."""

import argparse
from collections import Counter
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from .edits import finish, launch
from .long_session import apply, check, encode, request, sequence


def replay(binary, bundle, work, diagnostic, *, verify=False, stale=False):
    command = [binary, "--replay-bundle", bundle]
    if verify:
        command.append("--verify-files")
    result = subprocess.run(command, cwd=work, capture_output=True, timeout=15, env={})
    if result.returncode != int(stale) or result.stderr:
        raise ValueError(f"{command} unexpected exit: {result}")
    reply = json.loads(result.stdout)
    if stale:
        if reply["ok"] is not False or reply["diagnostic"]["code"] != "E_STALE":
            raise ValueError(f"missed changed dependency: {reply}")
    elif encode(reply) != encode(dict(version=1, ok=True, reproduced=True, diagnostic=diagnostic)):
        raise ValueError(f"first error changed on replay: {reply}")


def verify_edits(binary):
    counts = Counter()
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        empty, work = root / "empty", root / "project"
        work.mkdir()
        empty.mkdir()
        previous = {}
        with launch(work, [binary, "--session-v1"]) as session:
            try:
                for i, step in enumerate(sequence(6)):
                    files, message, trace, mismatch = step.snapshot.inputs(step.phase)
                    apply(work, previous, files)
                    previous = files
                    message.update(capture=True, seed=i)
                    reply = request(session, **message)
                    bundle = reply.pop("bundle", None)
                    check(step, reply, trace, mismatch, False)
                    # The deliberately deleted source prevents a complete snapshot.
                    if step.outcome in ("ok", "E_IO"):
                        if bundle is not None:
                            raise ValueError(f"{step.label}: unexpected bundle")
                        continue
                    if (not bundle or encode(bundle["request"]) != encode(message)
                            or {f["path"]: f["text"] for f in bundle["files"]} != files):
                        raise ValueError(f"{step.label}: incomplete snapshot")
                    path = root / "failure.json"
                    path.write_text(encode(bundle))
                    diagnostic = reply["diagnostic"]
                    replay(binary, path, work, diagnostic, verify=True)
                    # Rotate the changed file across source, timing and stimulus.
                    name = ("Lane.xdl", "Pair.xdlt", "run.jsonl")[counts[step.label] % 3]
                    (work / name).write_text(files[name] + "\n")
                    replay(binary, path, work, diagnostic, verify=True, stale=True)
                    replay(binary, path, empty, diagnostic)
                    (work / name).write_text(files[name])
                    if any(empty.iterdir()):
                        raise ValueError("replay extracted files into the working directory")
                    counts[step.label] += 1
                finish(session, 1)
            finally:
                if session.poll() is None:
                    session.kill()
    if counts != Counter({k: 6 for k in ("conflict", "name", "before", "after", "missing_module")}):
        raise ValueError(f"incomplete fault coverage: {counts}")
    print(f"{sum(counts.values())} live, stale and empty-directory checks each: {dict(counts)}")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, required=True)
    verify_edits(cli.parse_args().compiler.resolve(strict=True))
