"""Prepare, run, seal or replay independent edits with four offline HDL toolchains."""
from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path

from .contracts import changes, manifest, prepare, validate
from .hardware import FILES, tools
from .session import check, collect, finish, serve


def replay(paths, suite, answers, workers):
    """Recompile and verify archived drafts, never replace their original timings."""
    preflight = json.loads((answers / "preflight.json").read_text())
    records = [json.loads(line) for line in (answers / "attempts.jsonl").read_text().splitlines()]

    def compare(job, event):
        # Read each sealed answer under its historical name. The migrated
        # starter is byte-identical; evaluate it under today's tool identifier.
        archived = job["lang"] == "xdl"
        if archived:
            job = dict(job, lang="xumi")
        file = FILES[job["lang"]]
        folder = suite / job["task"]
        saved = "Trial.xdl" if archived else file
        name = f"{job['id']}/{event['number']}/{saved}"
        source = (answers / name).read_bytes()
        edits = changes((folder / "start" / file).read_bytes(), source)
        data = preflight["tasks"][job["task"]]
        cases = data["cases"]
        current = manifest(folder)
        if (current["kind"] != job["kind"] or
                current["cases"] != [{k: v for k, v in c.items() if k != "ports"} for c in cases]):
            raise ValueError(f"{name}: contract changed")
        if edits != {key: event[key] for key in edits}:
            raise ValueError(f"{name}: changed scope, regions or edit count")
        for side, tests in [("public", cases[:1]), ("independent", cases[1:])]:
            result = check(paths, folder, job, edits, source, tests)
            old = event[side]
            for key in ("compiled", "ok"):
                if old[key] != result[key]:
                    raise ValueError(f"{name}: {side} {key} changed: {result}")
            # Error details may contain tool-specific paths or temporary object names.
            def observations(report):
                return [{k: v for k, v in case.items() if k != "error"}
                        for case in report.get("cases", [])]
            if observations(old) != observations(result):
                raise ValueError(f"{name}: {side} hardware evidence changed: {result}")

    with ThreadPoolExecutor(workers) as pool:
        tasks = [pool.submit(compare, job, event) for job in records for event in job["events"]
                 if event["action"] == "submit"]
        for future in tasks:
            future.result()
    print(f"replayed {len(tasks)} drafts from {len(records)} sessions")


def main():
    parser = ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    for name, args in [("check", "xumi task"), ("create", "xumi suite root"), ("serve", "root"),
                       ("finish", "root"), ("collect", "root out"), ("replay", "xumi suite out")]:
        command = actions.add_parser(name)
        for key in args.split():
            command.add_argument(key, type=Path)
        if "xumi" in args:
            command.add_argument("--cache", type=Path, default=Path("target/stage94"))
        if name not in ("finish", "collect"):
            command.add_argument("-j", type=int, default=4)
    opts = parser.parse_args()
    if opts.action == "check":
        folders = {opts.task.name: opts.task}
        validate(tools(opts.xumi, opts.cache), folders, opts.j)
    elif opts.action == "create":
        prepare(opts.xumi, opts.cache, opts.suite, opts.root, opts.j)
    elif opts.action == "serve":
        serve(opts.root, opts.j)
    elif opts.action == "finish":
        finish(opts.root)
    elif opts.action == "collect":
        print(collect(opts.root, opts.out)["by_language"])
    else:
        replay(tools(opts.xumi, opts.cache), opts.suite, opts.out, opts.j)


if __name__ == "__main__":
    main()
