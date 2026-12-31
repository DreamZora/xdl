"""Compare RC2 and the frozen 86c candidate in live and fresh V1 processes."""
import argparse
from contextlib import ExitStack
from hashlib import sha256
from pathlib import Path
import signal
from tempfile import TemporaryDirectory

from xumi_tools.coverage import decode, require
from xumi_tools.project import digest, encoded
from ..stage74edits.measure import finish, launch, timeout
from ..stage86edits import RC2, wire
from ..stage86edits.measure import exchange
from ..stage86reuse import PATCH
from . import fingerprint, write
from .cases import schedule
from .locks import exercise
from .verify import DIFF, check_pair

RESULTS = Path(__file__).with_name("results.json")


def compilers(patch=PATCH):
    build = decode(patch.with_name("build.json").read_bytes())
    require(digest(patch) == build["patch"] and build["compiler"] != RC2, "wrong patch or build")
    return {"rc2": RC2, "candidate": build["compiler"]}


def run(binaries, work, patch=PATCH):
    identity = compilers(patch)
    require({k: digest(p) for k, p in binaries.items()} == identity, "compiler mismatch")
    outputs, issues, history = {}, {}, []
    previous = {}
    streams = [sha256(), sha256()]
    with ExitStack() as stack:
        sessions = {}
        for name, exe in binaries.items():
            root = work / name
            root.mkdir()
            sessions[name] = stack.enter_context(launch(exe, root))
        for step in schedule():
            files, request = step.files, wire(step.request)
            changed = {p: v for p, v in files.items() if previous.get(p) != v}
            pairs = []
            for name, exe in binaries.items():
                root = work / name
                for stale in previous.keys() - files.keys():
                    (root / stale).unlink()
                write(root, changed)
                live = exchange(sessions[name], request)
                with TemporaryDirectory(dir=work) as temp:
                    write(Path(temp), files)
                    with launch(exe, temp) as fresh:
                        cold = exchange(fresh, request)
                        finish(fresh, step.rebuilt is None)
                pairs.append((live, cold))
            previous = files
            require(pairs[0] == pairs[1], ("RC2 and candidate bytes differ", step.name))
            for stream, raw in zip(streams, pairs[0], strict=True):
                stream.update(raw)
            hot, cold = map(decode, pairs[0])
            check_pair(step, hot, cold)
            info = dict(name=step.name, design=step.design)
            if hot["ok"]:
                info.update(rebuilt=hot["rebuilt"], plan_reused=hot["plan_reused"],
                            timing_rebound=hot["timing_rebound"])
                data = dict(artifacts={k: fingerprint(v) for k, v in hot["artifacts"].items()},
                            trace=fingerprint(hot["trace"]))
                if step.check == "raw":
                    info["difference"] = DIFF[step.design]
                    info["trace"] = data["trace"]
                else:
                    require(outputs.setdefault(step.design, data) == data, ("stale undo", step.name))
            else:
                info["code"] = hot["diagnostic"]["code"]
                error = dict(issue=hot["diagnostic"], prefix=hot.get("trace"))
                require(issues.setdefault(step.design, error) == error, ("changed error", step.name))
            history.append(info)
        for session in sessions.values():
            finish(session, True)

    locks = [exercise(exe, work / "locks" / name, work / "cache" / name, outputs,
                      {k: v["issue"] for k, v in issues.items()}) for name, exe in binaries.items()]
    require(locks[0] == locks[1], "compiler-dependent locks")
    require({k: digest(p) for k, p in binaries.items()} == identity, "compiler changed")
    return dict(compilers=identity, hot=streams[0].hexdigest(), fresh=streams[1].hexdigest(),
                inputs=fingerprint([(s.name, s.request, s.files) for s in schedule()]),
                history=history, outputs=outputs, errors=issues, locks=locks[0])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rc2", type=Path, required=True)
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--output", type=Path, help="save to a new file instead of checking the archive")
    args = parser.parse_args()
    signal.signal(signal.SIGALRM, timeout)
    with TemporaryDirectory() as tmp:
        result = run(dict(rc2=args.rc2.resolve(), candidate=args.candidate.resolve()), Path(tmp))
    if args.output:
        with args.output.open("xb") as f:
            f.write(encoded(result))
    else:
        require(encoded(result) == RESULTS.read_bytes(), "archive differs")
    print(f"{len(result['history'])} V1 steps x 2 modes x 2 compilers and lock replay passed")
