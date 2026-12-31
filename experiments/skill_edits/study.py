"""Only the skill varies. Keep the existing ordinary CLI workflow in all three arms."""
from argparse import ArgumentParser
from importlib import import_module
import json
from pathlib import Path
from random import Random
import shutil
import subprocess
from tempfile import TemporaryDirectory

from experiments.evidence import snapshot
from experiments.stage72 import require
from experiments.stage165 import judge, packets
from experiments.stage165.replay import packet
from experiments.stage165.trial import Trial

HERE = Path(__file__).resolve().parent
VERSIONS = {
    "full": "bb8bf842a9e3d8b440dd08a9cf6318d8fec6929682c7eef9a0a8ef9136c5add3",
    "lean": "b1a3b75facfaa8f5dcf72fc89b2cae73e1d2caef1db6890c7a357e8dea6d8293",
}
FOLLOWUP = "265ad250ff75e9c35dd807deae3e951fd04964abd518941be6beb7c54927cfa8"
EXTRA = {"dsp": "feature", "queue": "fix", "layout": "refactor", "newdesign": "create"}


def project(domain):
    return (packets.HERE if domain in packets.DOMAINS else HERE) / domain


def score(exe, domain, task, source, *, orc=False, hardware=False):
    package = "experiments.stage165" if domain in packets.DOMAINS else __package__
    return judge.verify(exe, domain, task, source, orc=orc, hardware=hardware,
                        folder=project(domain), scorer=import_module(f"{package}.{domain}.oracle"))


def schedule():
    rng = Random(20261230)
    cases = [(domain, task, task) for domain in packets.DOMAINS for task in packets.TASKS]
    cases.extend((domain, "create" if kind == "create" else "edit", kind)
                 for domain, kind in EXTRA.items())
    rotations = {case: rng.sample(["plain", *VERSIONS], 3) for case in cases}
    n = 0
    for turn in range(3):
        rng.shuffle(cases)
        for case in cases:
            domain, task, kind = case
            arms = rotations[case]
            for arm in arms[turn:] + arms[:turn]:
                n += 1
                yield dict(id=f"{n:03}", domain=domain, task=task, kind=kind,
                           arm=arm, repetition=turn+1)


def assignments(followup):
    # Only these tasks had rejected drafts. Keep the original order and IDs.
    for job in schedule():
        if not followup or (job["domain"], job["task"]) in {("fabric", "feature"), ("dsp", "edit")}:
            yield job


def freeze_skills(work, followup):
    # These three skill editions predate Xumi. Retain their exact text and paths.
    directory = ".agents/skills/xdl"
    versions = dict(VERSIONS, lean=FOLLOWUP) if followup else VERSIONS
    for arm, revision in versions.items():
        with snapshot(revision, directory) as root:
            shutil.copytree(root / directory, work / arm)


def create(exe, work, followup):
    work.mkdir(parents=True)
    freeze_skills(work, followup)
    for job in assignments(followup):
        folder = work / job["id"]
        folder.mkdir()
        spec = packets.prepare(project(job["domain"]), job["task"], folder)
        spec.update(arm="plain", compiler=str(exe), collector=str(work / "notify"))
        if job["arm"] in VERSIONS:
            spec["skill"] = str(work / job["arm"])
        (folder / "assignment.json").write_text(json.dumps(spec))
        shutil.copyfile(packets.HERE / "trial.py", folder / "trial.py")


def preflight(exe, work, followup):
    """Test the exact opening material without opening any live packet."""
    for job in assignments(followup):
        if job["repetition"] != 1:
            continue
        with TemporaryDirectory() as temp:
            folder = shutil.copytree(work / job["id"], Path(temp) / "trial")
            with packet(folder):
                reply = subprocess.check_output(["python3", "-B", "trial.py", "open"])
                spec = json.loads(Path("assignment.json").read_text())
                if job["arm"] in VERSIONS:
                    path = work / job["arm"] / "SKILL.md"
                    require(reply.startswith(path.read_bytes()), job)
                else:
                    require("skill" not in spec, job)
                if job["arm"] != "plain":
                    continue
                trial = Trial(spec, json.loads(Path("review.json").read_text()))
                require(not trial.ordinary()[0], job)
                solution = project(job["domain"]) / job["task"] / "solution"
                for src in solution.glob("*.xum"):
                    require(src.name in spec["edit"], src)
                    shutil.copyfile(src, Path("draft") / src.name)
                ok, details = trial.ordinary()
                require(ok, (job, details))
                result = score(exe, job["domain"], job["task"], solution)
                require(result["ok"], (job, result.get("error")))
                print(job["domain"], job["task"], "checked")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    for name in ("create", "judge", "collect"):
        sub = commands.add_parser(name)
        sub.add_argument("work", type=Path)
        sub.add_argument("--followup", action="store_true", help="two previously failing tasks only")
        if name == "collect":
            sub.add_argument("answers", type=Path)
        else:
            sub.add_argument("compiler", type=Path)
    args = parser.parse_args()
    root = args.work.resolve()
    if args.action == "collect":
        packets.collect(root, args.answers, jobs=assignments(args.followup), project=project)
    else:
        compiler = args.compiler.resolve(strict=True)
        if args.action == "create":
            create(compiler, root, args.followup)
            preflight(compiler, root, args.followup)
        else:
            judge.run(compiler, root, assignments=assignments(args.followup), check=score)
